"""Adapt a trusted async WAV stream from the user's TTS engine to a workspace receipt."""
import asyncio
import os
import storage
from uuid import uuid4

import workspace
from db import settings


class WaveTool:
    def __init__(self,path,stream,ready=None,max_bytes=32*1024**2):
        self.path,self.stream,self.check,self.limit=path,stream,ready,max_bytes

    async def ready(self,source):
        if not workspace.status(self.path,settings(self.path),self.limit)["ready"]:
            return False
        return await self.check(source) if self.check else True

    async def submit(self,source,task_key,inputs):
        name=uuid4().hex+".wav"
        tmp=name+".tmp"
        with workspace.directory() as root:
            fd=storage.open(tmp,os.O_CREAT|os.O_EXCL|os.O_RDWR|storage.NOFOLLOW,0o600,dir_fd=root)
            try:
                with os.fdopen(fd,"w+b") as output:
                    async with asyncio.timeout(30 if source.family=="api" else None):
                        async for block in self.stream(source,task_key,inputs["inputs"]):
                            if output.tell()+len(block)>self.limit:
                                raise ValueError("speech exceeds workspace budget")
                            output.write(block)
                    output.seek(0)
                    header=output.read(12)
                    if header[:4]!=b"RIFF" or header[8:]!=b"WAVE":
                        raise ValueError("expected WAV speech")
                    output.flush()
                    os.fsync(fd)
                storage.rename(tmp,name,src_dir_fd=root,dst_dir_fd=root)
                storage.sync(root)
                return name
            except BaseException:
                try:
                    storage.unlink(tmp,dir_fd=root)
                except FileNotFoundError:
                    pass
                raise
