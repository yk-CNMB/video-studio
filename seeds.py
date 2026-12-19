"""Keep ComfyUI seed widgets portable across native and custom samplers."""
MAX_SEED = 2_147_483_647


def bounded(value):
    if isinstance(value, bool) or isinstance(value, float) and not value.is_integer():
        raise ValueError("种子必须是整数")
    return (int(value) - 1) % MAX_SEED + 1


def normalize(graph):
    """Mutate only a private workflow copy. Never replace linked sockets."""
    for node in graph.values():
        inputs = node["inputs"]
        for field in ("seed", "noise_seed"):
            if field in inputs and not isinstance(inputs[field], list):
                inputs[field] = bounded(inputs[field])
    return graph
