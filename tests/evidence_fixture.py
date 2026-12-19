from examples.demo import study


def v2():
    raw = study()
    raw["schema_version"] = 2
    raw["design"]["dispatch_lag_budget_ms"] = 100
    for i, run in enumerate(raw["runs"]):
        run["capture_id"] = f"capture-{i}"
        for j, row in enumerate(run["requests"]):
            arrival = j * run["window_ms"] // len(run["requests"])
            row.update(arrival_offset_ms=arrival, dispatch_offset_ms=arrival + i)
    return raw
