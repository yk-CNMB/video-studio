"""Deterministic project import, effective-time states and immutable shot contexts."""
import json
from contextlib import contextmanager
import re
from uuid import uuid4

from db import connect

HEADING = re.compile(r"(?m)^[ \t]*(?:第[零〇一二两三四五六七八九十百千万\d]+[章节回集]|Chapter\s+\d+)[^\n]*", re.I)


def import_novel(path, title, raw, style="", *, description=""):
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("gb18030")
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text or "\x00" in text:
        raise ValueError("invalid novel")
    starts = sorted({0, len(text), *(m.start() for m in HEADING.finditer(text))})
    episodes = []
    with connect(path) as db:
        project = db.execute("INSERT INTO projects(title,description) VALUES (?,?)", (title,description)).lastrowid
        if style.strip():
            db.execute("INSERT INTO director_rulebook(project_id,category,rule_text,template) VALUES (?, 'visual', ?,1)",(project,style.strip()))
        for seq, (a,b) in enumerate(zip(starts, starts[1:]), 1):
            body = text[a:b].strip()
            eid = uuid4().hex
            episodes.append(eid)
            db.execute("INSERT INTO episodes VALUES (?,?,?,?,?,?)",
                       (eid, project, seq, body.splitlines()[0][:80], body, body[:160]))
    return project, episodes


def entity(path, project, name, initial, kind="character"):
    with connect(path) as db:
        return db.execute("""INSERT INTO world_bible(project_id,entity_name,entity_type,physical_state)
                           VALUES (?,?,?,?)""", (project,name,kind,initial)).lastrowid


@contextmanager
def transaction(path, connection=None):
    if connection is not None:
        yield connection
        return
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        yield db


def set_state(path, who, episode, number, description, *, connection=None):
    with transaction(path, connection) as db:
        row = db.execute("SELECT project_id,seq FROM episodes WHERE id=?", (episode,)).fetchone()
        if not row:
            raise ValueError("unknown episode")
        project, seq = row
        change = db.execute("""INSERT INTO entity_state_history
            (project_id,entity_id,episode_id,shot_no,description) VALUES (?,?,?,?,?)""",
                            (project,who,episode,number,description)).lastrowid
        invalidate(db,project,seq,number,who)
        return change


def invalidate(db,project,seq,number,who):
    # A later explicit state supersedes this one. Only flag shots using this entity.
    db.execute("""UPDATE shots SET needs_review=1 WHERE id IN (
      SELECT s.id FROM shots s JOIN episodes e ON e.id=s.story_episode
      JOIN shot_snapshots snap ON snap.shot_id=s.id
      WHERE e.project_id=? AND (e.seq,s.shot_no)>=(?,?)
      AND snap.revision=(SELECT max(revision) FROM shot_snapshots WHERE shot_id=s.id)
      AND EXISTS(SELECT 1 FROM json_each(snap.payload,'$.entities')
                 WHERE json_extract(value,'$.id')=?)
      AND NOT EXISTS(SELECT 1 FROM entity_state_history h JOIN episodes n ON n.id=h.episode_id
        WHERE h.retired=0 AND h.entity_id=? AND (n.seq,h.shot_no)>(?,?) AND (n.seq,h.shot_no)<=(e.seq,s.shot_no)))""",
               (project,seq,number,who,who,seq,number))



def context(db, episode, number, cast):
    ep = db.execute("""SELECT e.project_id,e.seq,p.style FROM episodes e
                      JOIN projects p ON p.id=e.project_id WHERE e.id=?""", (episode,)).fetchone()
    if not ep:
        raise ValueError("unknown episode")
    project, seq, style = ep
    people = []
    for who in dict.fromkeys(cast):
        person = db.execute("SELECT * FROM world_bible WHERE project_id=? AND id=?",
                            (project,who)).fetchone()
        if not person:
            raise ValueError("entity outside project")
        state = db.execute("""SELECT h.id,h.description FROM entity_state_history h
            JOIN episodes e ON h.episode_id=e.id WHERE h.retired=0 AND h.entity_id=?
            AND (e.seq,h.shot_no)<=(?,?) ORDER BY e.seq DESC,h.shot_no DESC,h.id DESC LIMIT 1""",
                           (who,seq,number)).fetchone()
        refs = [dict(r) for r in db.execute("SELECT * FROM entity_references WHERE entity_id=? AND active", (who,))]
        people.append(dict(id=who,name=person["entity_name"], state_id=state[0] if state else None,
                           state=state[1] if state else person["physical_state"], references=refs))
    rules = [dict(r) for r in db.execute("""SELECT id,revision,category,rule_text FROM director_rulebook
             WHERE enabled AND project_id=? ORDER BY template,id""", (project,))]
    return dict(entities=people,style=style,rules=rules,episode=episode,number=number)


def snapshot(path, episode, number, cast, *, connection=None, frozen=None):
    with transaction(path, connection) as db:
        payload = frozen or context(db, episode, number, cast)
        shot = db.execute("""INSERT INTO shots(episode_id,story_episode,shot_no,input_type,input_source,status)
            VALUES (?,?,?,'text',?,'STORYBOARD_PENDING') ON CONFLICT(episode_id,shot_no)
            DO UPDATE SET needs_review=0 WHERE shots.story_episode=excluded.story_episode
            RETURNING id""", (episode,episode,number,"episode:"+episode)).fetchone()
        if not shot:
            raise ValueError("legacy shot conflict")
        rev = db.execute("SELECT coalesce(max(revision),0)+1 FROM shot_snapshots WHERE shot_id=?", shot).fetchone()[0]
        db.execute("INSERT INTO shot_snapshots VALUES (?,?,?)", (shot[0],rev,json.dumps(payload,ensure_ascii=False)))
        return shot[0],rev


def read_snapshot(path, shot, revision):
    with connect(path) as db:
        row = db.execute("SELECT payload FROM shot_snapshots WHERE shot_id=? AND revision=?",
                         (shot,revision)).fetchone()
        if row is None:
            raise KeyError((shot,revision))
        return json.loads(row[0])
