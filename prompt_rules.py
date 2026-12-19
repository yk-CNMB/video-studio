"""Shared visual constraints for initial writing, adaptation and repairs."""
FRAME = """
只描述快门按下时可见的一帧。先在内部区分镜头开始前、首帧、镜头结束三种状态，positive 只写首帧。
按主体和可见动作、空间与取景、材质光照、风格组织。每个物体只命名一次，把数量、颜色、归属和连接位置紧邻主体写明。
将抽象否定改成可见证据，例如未点亮的灯写成暗色玻璃、清晰可见的冷灯丝、照明来自窗外。不要把下一拍的动作或结果写进正向词。
关键结构必须占足够画幅，必要时选择近景或侧面视角。减少无关道具、遮挡和复杂手势，不删原文必需实体。
目标模型偏标签时用精炼标签，涉及归属或时序的关系保留短语。自然语言模型用短句。负面词仅列可能出现的错误，不能排除必需物体。
输出前逐项交叉检查首帧与前镜状态、道具连接、数量、光源和正负词冲突。不得杜撰 LoRA 或模型专用语法。按原 schema 输出，不输出推理过程。
"""
REPAIR = """
先锁定上轮正确的身份、构图与相对位置，优先修复有证据的硬伤。局部修复只描述目标区域应有的外观，明确其他区域保持原样。
若同类缺陷重复出现，检查是提示词矛盾、物体比例太小还是机位遮挡，换用另一可执行策略，不追加重复形容词。
"""


def visual_guide(target):
    """Use only the detected model family, never interpret model names as instructions."""
    import re
    name=str(target.get("model","")).lower()
    common=("""
    用一条简短的画面主旨决定删留。先排主体、数量和视线，再交代前中后景遮挡关系和光源方向。
    多人时用画面左、右固定角色，把衣着、姿势、持物分别绑定；不要把所有人的属性放在同一串标签中。
    复杂部件用整体与局部关系描述，例如 one brass lamp with a red switch embedded in its base。
    同一画面只选一个视角与主要光源。不堆叠相互竞争的风格、镜头或泛化质量词。不要虚构人物、作者或触发词。
    """)
    if re.search(r"(?<![a-z])anima(?![a-z])",name):
        style="Anima：用少量小写英文标签确定主体数量、外观、景别与风格；把空间位置、动作关系写成紧凑的英文句子。标签用空格替代下划线，不擅自提高权重。"
    elif re.search(r"novel[ _-]?ai|(?<![a-z])nai(?![a-z])",name):
        style="NovelAI：把场景和人数放在前面，按主体分组英文标签，用一句英文说明互动。只有单个提示词框时保留角色方位，禁用 SD 权重语法及虚构的分栏符。"
    elif "flux" in name:
        style="FLUX：使用连贯的自然语言，先明确主体和构图，再补材料质感、焦点和照明。用期望的可见效果替代否定语句，negative 留空。"
    elif re.search(r"sd[ _-]?xl|stable[ _-]?diffusion[ _-]?xl",name):
        style="SDXL：核心概念前置，主体外观与环境分别成组，使用清晰短语。只为反复出现的具体错误给出精简负面词，避免通用长清单。"
    else:
        style="未知模型使用简洁的自然语言，不添加特殊权重或控制符。"
    if target.get("platform")=="ComfyUI" and "negative" not in target.get("inputs",[]):
        style+="当前工作流没有负面词入口，negative 必须为空，将约束改写为可见特征。"
    return common+style
