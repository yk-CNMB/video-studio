"""Local mux and inspection, bounded threads and an isolated media directory."""
import hashlib
import json
import os
import storage
import re

import media8
import workspace


def digest(name):
    media8.safe(name)
    with workspace.directory() as root:
        with os.fdopen(storage.open(name,os.O_RDONLY|storage.NOFOLLOW,dir_fd=root),"rb") as src:
            return hashlib.file_digest(src,"sha256").hexdigest()


def streams(name):
    result=workspace.sandbox(["ffprobe","-v","error","-protocol_whitelist","file",
        "-show_entries","stream=codec_type,width,height,duration,start_time,avg_frame_rate",
        "-of","json",media8.safe(name)],capture=True)
    return {s["codec_type"]:s for s in json.loads(result.stdout)["streams"]}


def measure(name,expected,spoken):
    info=streams(name)
    errors=[]
    if not {"audio","video"}<=info.keys():
        return dict(errors=["missing_stream"])
    v,a=info["video"],info["audio"]
    video=round(float(v["duration"])*1000)
    audio=round(float(a["duration"])*1000)
    skew=round(1000*abs(float(v["start_time"])-float(a["start_time"])))
    if abs(video-expected)>100:
        errors.append("duration")
    if abs(audio-video)>100 or skew>80:
        errors.append("sync")
    log=workspace.sandbox(["ffmpeg","-nostdin","-hide_banner","-nostats","-xerror",
        "-threads","1","-filter_threads","1","-protocol_whitelist","file","-i",name,
        "-vf","blackdetect=d=0.5:pix_th=0.10","-af","silencedetect=n=-48dB:d=0.12,volumedetect",
        "-f","null","-"],capture=True,timeout=600).stderr.decode(errors="replace")
    if "black_start:" in log:
        errors.append("black")
    peaks=re.findall(r"max_volume: ([-.0-9]+) dB",log)
    peak=float(peaks[-1]) if peaks else None
    if peak is None:
        errors.append("no_samples")
    elif peak>=-0.1:
        errors.append("peak")
    starts=[round(float(t)*1000) for t in re.findall(r"silence_start: ([0-9.]+)",log)]
    ends=[round(float(t)*1000) for t in re.findall(r"silence_end: ([0-9.]+)",log)]
    silent=list(zip(starts,ends))
    for start,length in spoken:
        overlap=sum(max(0,min(end,start+length)-max(begin,start)) for begin,end in silent)
        if overlap>=.9*length or peak is not None and peak < -48:
            errors.append("silent_dialogue")
            break
    return dict(video_ms=video,audio_ms=audio,skew_ms=skew,peak_db=peak,errors=errors)


def source(name):
    return ["-threads","1","-protocol_whitelist","file","-i",media8.safe(name)]


def voice_errors(clips):
    # Test the isolated voice before background music can mask a missing line.
    for clip in clips:
        log=workspace.sandbox(["ffmpeg","-v","info","-nostdin","-nostats",
            *source(clip["filename"]),"-map","0:a:0","-af","volumedetect","-f","null","-"],
            capture=True,timeout=120).stderr.decode(errors="replace")
        peaks=re.findall(r"max_volume: ([-.0-9]+) dB",log)
        if not peaks or float(peaks[-1]) < -48:
            return ["silent_dialogue"]
    return []


def shot(path,recipe,attempt):
    name=recipe["video_file"]
    ms=recipe["duration"]
    width,height=recipe["size"]
    args=source(name)
    tracks=[]
    filters=[]
    if recipe["native"] and "audio" in streams(name):
        filters.append("[0:a:0]aresample=48000,asetpts=PTS-STARTPTS,volume=0.8[native]")
        tracks.append("[native]")
    index=1
    for clip in recipe["clips"]:
        args.extend(source(clip["filename"]))
        filters.append(f"[{index}:a:0]aresample=48000,asetpts=PTS-STARTPTS,adelay={clip['start_ms']}:all=1[d{index}]")
        tracks.append(f"[d{index}]")
        index+=1
    for field,volume in (("ambience",0.35),("music",0.18)):
        if recipe[field]:
            args.extend(["-stream_loop","-1",*source(recipe[field])])
            filters.append(f"[{index}:a:0]aresample=48000,asetpts=PTS-STARTPTS,volume={volume}[m{index}]")
            tracks.append(f"[m{index}]")
            index+=1
    if not tracks:
        filters.append("anullsrc=r=48000:cl=stereo[silence]")
        tracks.append("[silence]")
    gain=max(.3,.85**attempt)*recipe.get("gain",1.0)
    filters.append("".join(tracks)+f"amix=inputs={len(tracks)}:normalize=0,volume={gain},"
                   "alimiter=limit=0.88:level=false:latency=true,apad[out]")
    vf=(f"setpts=PTS-STARTPTS,fps=24,scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p")
    args+=["-filter_complex",";".join(filters),"-map","0:v:0","-map","[out]","-vf",vf,
           "-t",str(ms/1000),"-c:v","libx264","-preset","veryfast","-crf","18",
           "-ar","48000","-ac","2","-c:a","aac","-b:a","160k","-movflags","+faststart"]
    return media8.publish(path,args,"mp4",max(1024**2,ms*2048))


def join(path,recipe,attempt):
    manifest=[]
    for part in recipe["parts"]:
        name=part["file"]
        if digest(name)!=part["digest"]:
            raise ValueError("shot digest mismatch")
        prefix = "" if os.name == "nt" else "/work/"
        manifest.append(f"file 'file:{prefix}{name}'\nduration {part['ms']/1000:.3f}\n")
    args=["-protocol_whitelist","file,pipe","-f","concat","-safe","0","-i","pipe:0",
          "-map","0:v:0","-map","0:a:0","-c:v","copy"]
    if attempt==1:
        args+=["-c:a","copy"]
    else:
        args+=["-af","aresample=async=1:first_pts=0,apad","-c:a","aac","-b:a","160k"]
    args+=["-t",str(recipe["duration"]/1000),"-movflags","+faststart"]
    return media8.publish(path,args,"mp4",recipe["duration"]*2048,stdin="".join(manifest).encode())
