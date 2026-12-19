"""Guard the Alpha158 signal baseline even when launched directly via qrun."""
from qlib.data import D
from qlib.data.dataset import DatasetH

from .windows import validate_windows


BASELINE_LABEL = [["Ref($close, -2)/Ref($close, -1) - 1"], ["LABEL0"]]


def baseline_segments(handler, segments):
    """Do not let t+2 returns cross a training or validation boundary."""
    params = handler["kwargs"]
    if (handler.get("class") != "Alpha158" or params.get("freq", "day") != "day"
            or params.get("label") != BASELINE_LABEL):
        raise ValueError("基线只允许明确指定的日频 Alpha158 标签，请同步审阅标签和截止日")
    result = segments.copy()
    for part in ("train", "valid"):
        start, end = segments[part]
        days = D.calendar(start_time=start, end_time=end, freq="day")
        if len(days) < 3:
            raise ValueError(f"{part} 没有可用的已到期标签")
        result[part] = (start, days[-3])
    return result


class CheckedDataset(DatasetH):
    def __init__(self, handler, segments, **kwargs):
        # DatasetH instantiates (and may fit) the handler inside __init__.
        # Reject configuration errors before touching it.
        validate_windows({"task": {"dataset": {"kwargs": {
            "handler": handler, "segments": segments,
        }}}})
        super().__init__(handler=handler, segments=baseline_segments(handler, segments), **kwargs)

    def config(self, handler_kwargs=None, **kwargs):
        # A handler might already contain fitted statistics. Do not reuse
        # them for a different training split via DatasetH.config().
        if "segments" in kwargs or handler_kwargs:
            raise ValueError("变更训练窗口或 handler 必须新建并校验数据集")
        super().config(**kwargs)
