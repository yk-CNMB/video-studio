"""Normalize a single Markdown envelope. Never invent or merge model output."""
import re
import steps

STRICT = ("只做对比与硬伤核查，不打分。比较时逐项举证，不偏好出场顺序或新版本。"
          "reason 写具体位置、优劣依据和最有价值的修正，杜绝泛泛称赞。"
          "角色错位、物理穿帮、对白遗漏、严重不同步均属硬伤。未见或未听的内容不得臆测。")


def unwrap(text):
    if not isinstance(text,str):
        return text
    value=text.strip().lstrip("\ufeff").strip()
    match=re.fullmatch(r"\x60{3}(?:json)?\s*([\[{].*[\]}])\s*\x60{3}",value,re.I|re.S)
    return match[1] if match else value


def invalid(db,sid,stage,version,error,reply):
    errors=getattr(error,"errors",None)
    if errors:
        reasons=[".".join(map(str,e["loc"]))+" "+e["msg"] for e in errors(include_input=False,include_url=False)[:6]]
    else:
        reasons=[str(error)]
    message=steps.clean("模型返回内容不符合要求 · "+"；".join(reasons))[:1000]
    if sid:
        info=dict(steps.failure(error),version=version,preview=steps.clean(str(reply)[:500]),
                  advice="请检查模型能否按指定字段返回 JSON。分镜和提示词校验失败时暂停，修正后按播放继续。")
        steps.log(db,sid,stage,"校验模型回复","error",info,message)
    return message[:600]
