"""Cooperative cancellation for local recognition jobs."""


class RecognitionCancelled(Exception):
    pass


def check_cancelled(event):
    if event and event.is_set():
        raise RecognitionCancelled("已中断识别")
