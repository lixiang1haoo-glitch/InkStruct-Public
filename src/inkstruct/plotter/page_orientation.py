"""Document-page placement rules and preview coordinates."""

from dataclasses import dataclass

from ..document.flow_template import FlowTemplate
from .physical import PaperRegistration


def has_double_loop(template):
    return isinstance(template, FlowTemplate) and len(template.effective_loop) == 2


@dataclass(frozen=True)
class ParityOrientation:
    """Rotate one parity of the one-based page numbers in the written document."""

    rotate: str
    loop_only: bool = False

    def __post_init__(self):
        if self.rotate not in ("even", "odd") or type(self.loop_only) is not bool:
            raise ValueError("奇偶页摆放规则无效。")

    def angle(self, index, template):
        if self.loop_only and (not has_double_loop(template) or index < len(template.start_pages)):
            return None
        odd_page = index % 2 == 0
        return 180 if odd_page == (self.rotate == "odd") else 0


def preview_registration(width, height, angle):
    """Place a paper rectangle at the preview origin after turning it."""
    if angle == 180:
        return PaperRegistration((width, height), cosine=-1)
    return PaperRegistration((0, 0))
