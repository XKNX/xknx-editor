"""The Comment tab: the comment of the element selected last in a tree, and for a device its
installation hints too, each with bold, italic and underline. And the field for the comment of
the project, which Project Info shows."""

from __future__ import annotations

from collections.abc import Hashable
from typing import TYPE_CHECKING, cast

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.widgets.dpi import px
from editor_gui.widgets.rich_text_edit import RichTextEdit

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import ProjectService

_HINTS = "installation_hints"
_COMMENT = "comment"


class CommentPanel:
    def __init__(self, project: ProjectService) -> None:
        self._project = project
        self._hints = RichTextEdit("installation_hints")
        self._comment = RichTextEdit("comment")
        project.subscribe("storing", self._store)

    def render(self) -> None:
        if self._project.loading:
            # Without the comments. What is being typed stays in the fields until they are back.
            return
        target = self._project.comment_target if self._project.is_open else None
        comment = None if target is None else self._project.comment(*target)
        if target is None or comment is None:
            imgui.text_disabled(S.COMMENT_NOTHING_SELECTED)
            return
        kind, element_id = target
        style = imgui.get_style()
        # Each field gets the same share of the height; its row with the title and the buttons
        # comes with it.
        extra = imgui.get_frame_height() + 2.0 * style.item_spacing.y
        if kind == "device":
            hints = self._project.comment(kind, element_id, _HINTS) or ""
            # Below the first field as much room as below the second one, which also has the
            # window's padding.
            gap = style.window_padding.y
            height = (imgui.get_content_region_avail().y - 2.0 * extra - gap) / 2.0
            self._field(
                S.COMMENT_INSTALLATION_HINTS,
                self._hints,
                target,
                _HINTS,
                hints,
                max(height, px(60.0)),
            )
            imgui.set_cursor_pos_y(imgui.get_cursor_pos_y() + gap)
        else:
            _apply(self._project, self._hints.tick())
        height = max(imgui.get_content_region_avail().y - extra, px(60.0))
        self._field(S.GA_COMMENT, self._comment, target, _COMMENT, comment, height)

    def _field(
        self,
        title: str,
        editor: RichTextEdit,
        target: tuple[str, int],
        field: str,
        stored: str,
        height: float,
    ) -> None:
        key = (*target, field, self._project.download_generation)
        _apply(self._project, editor.render(key, stored, height, title))

    def tick(self) -> None:
        """Every frame: store an edit whose tab was left."""
        if self._project.loading:
            return
        _apply(self._project, self._hints.tick())
        _apply(self._project, self._comment.tick())

    def _store(self) -> None:
        """Before the project is closed or copied: store what is being typed."""
        _apply(self._project, self._hints.commit())
        _apply(self._project, self._comment.commit())


class ProjectCommentField:
    """The comment of the open project, as high as its text up to a limit."""

    def __init__(self, project: ProjectService) -> None:
        self._project = project
        self._edit = RichTextEdit("project_comment")
        project.subscribe("storing", self._store)

    def render(self) -> None:
        """The field with its buttons. Nothing while another thread holds the project: what is
        being typed stays in the field."""
        stored = None if self._project.loading else self._project.comment("project", 0)
        if stored is None:
            return
        line = imgui.get_text_line_height_with_spacing()
        height = min(max(self._edit.text_height(), 2.0 * line), 8.0 * line)
        key = ("project", 0, _COMMENT, self._project.download_generation)
        _apply(self._project, self._edit.render(key, stored, height, ""))

    def tick(self) -> None:
        """Every frame: store an edit whose tab was left."""
        if not self._project.loading:
            _apply(self._project, self._edit.tick())

    def _store(self) -> None:
        """Before the project is closed or copied: store what is being typed."""
        _apply(self._project, self._edit.commit())


def _apply(project: ProjectService, commit: tuple[Hashable, str] | None) -> None:
    """Store a finished edit in the project it was typed in."""
    if commit is None:
        return
    key, rtf = commit
    kind, element_id, field, session = cast(tuple[str, int, str, int], key)
    if session != project.download_generation:
        # Another project was opened during the edit: the id is another element there.
        return
    project.set_comment(kind, element_id, rtf, field)
