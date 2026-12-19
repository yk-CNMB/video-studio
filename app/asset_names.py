"""Publish readable filenames on the same filesystem without overwriting existing files."""
import os
import storage
import re
from contextlib import contextmanager
from pathlib import Path
import workspace

STEM = r"(?:[a-f0-9]{32,64}|(?:版本 [0-9]+|V[123]|成片 R[0-9]+|整集 R[0-9]+) · #[0-9]+)"


@contextmanager
def publication():
    changes=[]
    def publish(db,aid,original,master_revision=None):
        row=db.execute("SELECT asset_type,version_no,variant_label FROM asset_versions WHERE id=?",(aid,)).fetchone()
        if master_revision is not None:
            title=f"整集 R{master_revision}"
        else:
            title=row[2] if row[0]=="video" else ("成片 R" if row[0]=="final" else "版本 ")+str(row[1])
        new=f"{title} · #{aid}"
        if not re.fullmatch(STEM,new) or Path(original).name!=original:
            raise ValueError("素材命名不合法")
        new+=Path(original).suffix
        with workspace.directory() as root:
            storage.link(original,new,src_dir_fd=root,dst_dir_fd=root,follow_symlinks=False)
            changes.append((original,new))
            storage.sync(root)
        if master_revision is None:
            db.execute("UPDATE asset_versions SET file_path=? WHERE id=?",(new,aid))
        return new
    committed=False
    try:
        yield publish
        committed=True
    finally:
        if changes:
            with workspace.directory() as root:
                for old,new in changes:
                    try:
                        storage.unlink(old if committed else new,dir_fd=root)
                    except FileNotFoundError:
                        pass
