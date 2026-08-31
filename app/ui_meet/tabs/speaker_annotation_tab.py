"""声音标注 tab：复核机器的判断，给认不出来的声音命名。"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[3]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import gradio as gr

from app.ui_meet.context import meeting_context
from config.settings import use_utf8_output


class SpeakerAnnotationTab:
    """Review what the voice library guessed, and teach it who is who."""

    LABEL = "声音标注"
    FILTERS = ("待我确认", "完全没认出来的", "全部")
    INTRO = (
        "每场会结束后，每个说话人都会带一段样本存到这里，并附上我的判断：\n"
        "**认得出来的直接标好**（你复核一下就行），把握不足的给个「疑似」，"
        "**完全认不出来的留空**等你来写。\n\n"
        "确认之后，下次再遇到同一个人就自动认出来，纪要里的 Action Plan 直接落到他名下。"
        "一个人可以有多条声纹（不同麦克风、不同会议），越攒越准。"
    )

    def __init__(self) -> None:
        self.directory = meeting_context.directory
        # Filled in by build(); the record tab reads `which` and `outputs`
        # so finishing a meeting can refresh this tab.
        self.which = None
        self.outputs = []

    # ---- data ------------------------------------------------------------

    def _voice_label(self, voice: dict) -> str:
        """The dropdown line: where it came from, and what we think it is."""
        library = self.directory
        if voice.get("person_id"):
            mark = "✔" if voice.get("confirmed") else f"→{library.person_name(voice['person_id'])}?"
        elif voice.get("suggested_person_id"):
            mark = f"疑似 {library.person_name(voice['suggested_person_id'])}?"
        else:
            mark = "未知"
        meeting = voice.get("meeting") or "未命名会议"
        return f"[{mark}] {meeting} · {voice.get('speaker', '?')} · {voice.get('seconds', 0):.0f}s"

    def voice_list(self, which: str) -> list[dict]:
        library = self.directory
        if which == self.FILTERS[1]:
            return [v for v in library.unassigned if not v.get("suggested_person_id")]
        if which == self.FILTERS[2]:
            return list(library.voices)
        return library.unconfirmed

    def people_rows(self) -> list[list]:
        return [
            [row["name"], row["samples"], row["confirmed"], row["last_seen"],
             "、".join(row["meetings"][:3])]
            for row in self.directory.roster()
        ]

    def refresh(self, which: str = FILTERS[0]) -> tuple:
        """Everything on this tab that depends on the library's contents.

        Returned in the order of `self.outputs`, so the record tab can splice
        it onto its own outputs after a meeting adds new samples.
        """
        library = self.directory
        choices = [(self._voice_label(v), v["id"]) for v in self.voice_list(which)]
        names = library.names()
        unknown = len([v for v in library.unassigned if not v.get("suggested_person_id")])
        summary = (
            f"人员库 **{len(names)}** 人"
            + (f"（{'、'.join(names[:10])}{'…' if len(names) > 10 else ''}）" if names else "")
            + f"，声纹样本 **{len(library.voices)}** 条，"
            f"其中待确认 **{len(library.unconfirmed)}** 条（完全没认出来的 {unknown} 条）"
        )
        return (
            gr.update(choices=choices, value=choices[0][1] if choices else None),
            self.people_rows(),
            summary,
            gr.update(choices=names, value=None),
        )

    # ---- handlers --------------------------------------------------------

    def on_select_voice(self, voice_id: str):
        """Pre-fill the name box with our best guess, blank when we have none."""
        library = self.directory
        voice = library.voice(voice_id) if voice_id else None
        if not voice:
            return None, "左边选一条声音。", gr.update(choices=library.names(), value=None)

        clip = voice["clip"] if voice.get("clip") and Path(voice["clip"]).exists() else None
        guess = voice.get("person_id") or voice.get("suggested_person_id")
        guess_name = library.person_name(guess) if guess else ""
        score = voice.get("suggested_score", 0.0)

        if voice.get("confirmed"):
            verdict = f"已确认是 **{guess_name}**。若标错了可以改。"
        elif voice.get("person_id"):
            verdict = f"我判断是 **{guess_name}**（相似度 {score:.2f}）—— 听一下，对就点确认，不对就改。"
        elif guess_name:
            verdict = f"可能是 **{guess_name}**（相似度 {score:.2f}），但把握不够，你来定。"
        else:
            verdict = f"**没认出来**（与库里最高相似度 {score:.2f}）。你听一下是谁。"

        detail = (
            f"{verdict}\n\n"
            f"来自会议 **{voice.get('meeting') or '未命名'}**，聚类标签 `{voice.get('speaker')}`，"
            f"样本 {voice.get('seconds', 0):.0f} 秒，录入于 {voice.get('created')}。"
        )
        return clip, detail, gr.update(choices=library.names(), value=guess_name or None)

    def save_label(self, voice_id: str, name: str, which: str):
        if not voice_id:
            return "没有选中任何声音。", *self.refresh(which)
        if not (name or "").strip():
            return "名字空着 —— 如果是想撤销标注，点「清空标注」。", *self.refresh(which)

        library = self.directory
        voice = library.voice(voice_id)
        is_new = library.person_by_name(name) is None
        person = library.assign(voice_id, name)
        total = len(library.voices_of(person["id"]))
        message = (
            f"✅ 这段声音已确认为 **{person['name']}**"
            + ("（新建人员）" if is_new else f"（该人员现有 {total} 条声纹，样本越多越准）")
            + f"。来自 {voice.get('meeting') or '未命名会议'} 的 `{voice.get('speaker')}`。"
        )
        return message, *self.refresh(which)

    def clear_label(self, voice_id: str, which: str):
        """Leave it blank — for a wrong guess you cannot replace with a name."""
        if not voice_id:
            return "没有选中任何声音。", *self.refresh(which)
        self.directory.unassign(voice_id)
        return "已清空这条的标注，留待以后再认。", *self.refresh(which)

    def drop_voice(self, voice_id: str, which: str):
        """Discard a sample not worth keeping — noise, or two people merged."""
        if not voice_id:
            return "没有选中任何声音。", *self.refresh(which)
        self.directory.delete_voice(voice_id)
        return "🗑 已丢弃这条样本。", *self.refresh(which)

    def rename_person(self, old: str, new: str, which: str):
        library = self.directory
        person = library.person_by_name(old)
        if not person or not (new or "").strip():
            return "选一个人并填写新名字。", *self.refresh(which)
        target = library.person_by_name(new)
        if target and target["id"] != person["id"]:
            moved = library.merge_people(person["id"], target["id"])
            return f"✅ {old} 的 {moved} 条声纹已并入已存在的 {target['name']}。", *self.refresh(which)
        library.rename_person(person["id"], new)
        return f"✅ {old} 已改名为 {new.strip()}。", *self.refresh(which)

    def merge_person(self, source: str, target: str, which: str):
        library = self.directory
        one, two = library.person_by_name(source), library.person_by_name(target)
        if not one or not two:
            return "两边都要选一个人。", *self.refresh(which)
        if one["id"] == two["id"]:
            return "选的是同一个人。", *self.refresh(which)
        moved = library.merge_people(one["id"], two["id"])
        return (
            f"✅ 已把 {source} 的 {moved} 条声纹并入 {target}，{source} 已删除。",
            *self.refresh(which),
        )

    def forget_person(self, name: str, which: str):
        library = self.directory
        person = library.person_by_name(name)
        if not person:
            return "先选一个人。", *self.refresh(which)
        removed = library.delete_person(person["id"])
        return f"🗑 已忘记 {name}，连同 {removed} 条声纹。", *self.refresh(which)

    # ---- layout ----------------------------------------------------------

    def build(self) -> None:
        gr.Markdown(self.INTRO)
        self.summary = gr.Markdown()

        with gr.Row():
            with gr.Column(scale=3):
                gr.Markdown("### 声纹样本")
                self.which = gr.Radio(label="看哪些", choices=list(self.FILTERS),
                                      value=self.FILTERS[0])
                self.voice_pick = gr.Dropdown(label="选一条声音", choices=[], value=None)
                self.clip_audio = gr.Audio(label="样本音频", type="filepath", interactive=False)
                self.clip_detail = gr.Markdown()
                self.name_input = gr.Dropdown(
                    label="这是谁？（可直接输入新名字，也可从人员库里选）",
                    choices=[], allow_custom_value=True, value=None,
                )
                with gr.Row():
                    self.save_button = gr.Button("确认 / 保存", variant="primary")
                    self.clear_button = gr.Button("清空标注")
                    self.drop_button = gr.Button("丢弃这条")

            with gr.Column(scale=2):
                gr.Markdown("### 人员库")
                self.people = gr.Dataframe(
                    headers=["姓名", "声纹数", "已确认", "最近一次", "出现过的会议"],
                    datatype=["str", "number", "number", "str", "str"],
                    interactive=False, wrap=True,
                )
                self.person = gr.Dropdown(label="选一个人", choices=[], value=None)
                self.new_name = gr.Textbox(label="改名（填已存在的名字则合并为同一人）", lines=1)
                with gr.Row():
                    self.rename_button = gr.Button("改名 / 合并")
                    self.forget_button = gr.Button("删除这个人")
                self.merge_into = gr.Dropdown(label="或者：把上面选中的人并入这个人",
                                              choices=[], value=None)
                self.merge_button = gr.Button("合并")

        self.status = gr.Markdown()
        self.refresh_button = gr.Button("刷新")
        # The order refresh() returns, so other tabs can splice it on.
        self.outputs = [self.voice_pick, self.people, self.summary, self.person]

    def wire(self) -> None:
        self.which.change(self.refresh, inputs=[self.which], outputs=self.outputs)
        self.voice_pick.change(self.on_select_voice, inputs=[self.voice_pick],
                               outputs=[self.clip_audio, self.clip_detail, self.name_input])
        self.save_button.click(self.save_label,
                               inputs=[self.voice_pick, self.name_input, self.which],
                               outputs=[self.status, *self.outputs])
        self.clear_button.click(self.clear_label, inputs=[self.voice_pick, self.which],
                                outputs=[self.status, *self.outputs])
        self.drop_button.click(self.drop_voice, inputs=[self.voice_pick, self.which],
                               outputs=[self.status, *self.outputs])
        self.rename_button.click(self.rename_person,
                                 inputs=[self.person, self.new_name, self.which],
                                 outputs=[self.status, *self.outputs])
        self.merge_button.click(self.merge_person,
                                inputs=[self.person, self.merge_into, self.which],
                                outputs=[self.status, *self.outputs])
        self.forget_button.click(self.forget_person, inputs=[self.person, self.which],
                                 outputs=[self.status, *self.outputs])
        self.refresh_button.click(self.refresh, inputs=[self.which], outputs=self.outputs)
        self.person.change(lambda: gr.update(choices=self.directory.names()),
                           outputs=[self.merge_into])


def demo_annotate() -> None:
    """Builds the tab against the real library, without launching a server."""
    tab = SpeakerAnnotationTab()
    print(f"人员库 : {len(tab.directory.names())} 人，"
          f"声纹 {len(tab.directory.voices)} 条")
    for which in SpeakerAnnotationTab.FILTERS:
        print(f"筛选「{which}」-> {len(tab.voice_list(which))} 条")

    with gr.Blocks():
        tab.build()
        tab.wire()
    assert len(tab.outputs) == 4, tab.outputs
    assert len(tab.refresh()) == len(tab.outputs), "refresh 的返回数必须和 outputs 对齐"
    print("标注 tab 构建 OK")


def main() -> None:
    use_utf8_output()
    demo_annotate()


if __name__ == "__main__":
    main()
