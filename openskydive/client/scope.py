"""Client-owned task scope. Only user input can mark a task read-only."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..actions import Action
from ..safety import downgrade_for_guide

# The stock A abstention carries no question a user can answer in scope.
STEP_ABSTENTION = "Please clarify the next step or identify a visible target."

_WITHDRAWAL = re.compile(
    r"(?:(?:please|just|now|no|wait) )*(?:(?:stop+|cancel+|halt|pause|freeze|abort|wait)"
    r"(?: it| (?:right )?now| what you(?: are|'re) doing| (?:typing|clicking|moving|working)|"
    r" (?:(?:my|this|the) )?(?:current )?(?:task|operation|action|request))?|no|hold on|never ?mind|"
    r"(?:don't|do not) (?:click|move|continue|type|press)|(?:i'll|i will|let me) take over|"
    r"i(?:'m| am) taking over)(?: please)?|"
    r"(?:[请請]|你|先|快|[赶趕][紧緊]|[马馬]上|等下|等等|不[对對])*(?:停+(?:止|下(?:[来來])?|一下|手)?|[暂暫]停一下|"
    r"(?:停止|[暂暫]停|取消)(?:(?:[这這][个個]|[当當]前的?)?(?:任[务務]|操作|[请請]求|[输輸]入|[点點][击擊]|[执執]行))?|"
    r"算了|到此[为為]止|(?:[别別]|不要)(?:再)?(?:[动動]|[点點]|按|[点點][击擊]|操作|[输輸]入|[继繼][续續])|不要|不用|不[对對]|"
    r"我(?:自己)?[来來](?:接管|操作)?|我接管|[让讓]我[来來]|等一下|等等|等[会會][儿兒]?)(?:吧|了)?",
    re.I,
)


def standalone_withdrawal(text: str) -> bool:
    """Recognize a complete withdrawal without extracting commands from a label or quoted value."""
    if not text or len(text) > 100:
        return False
    words = re.sub(r"[\s，,。.！!？?、；;…\ufe50\ufe51\ufe52\ufe54\ufe56\ufe57]+", " ", text.replace("’", "'")).strip()
    if re.search(r"[\u4e00-\u9fff]", words):
        words = words.replace(" ", "")
    return bool(_WITHDRAWAL.fullmatch(words))


# Paired quotes delimit a literal label or value. Apostrophes in words belong to the word.
_LITERAL = re.compile(
    r'''"(?:[^"\\\r\n]|\\[^\r\n])*"|“[^”\r\n]*”|「[^」\r\n]*」|『[^』\r\n]*』'''
    r"|‘(?:[^’\r\n]|(?<=[a-zA-Z])’(?=[a-zA-Z]))*(?:(?<![a-zA-Z])’|’(?![a-zA-Z]))"
    r"|(?<![a-zA-Z0-9])'(?:[^'\r\n]|(?<=[a-zA-Z])'(?=[a-zA-Z]))*(?:(?<![a-zA-Z])'|'(?![a-zA-Z]))"
)
_MARK = (
    r"定位(?:一下)?(?:$|(?=[\s，。！？\ufffc]|.+(?:图标|按钮|位置)))|"
    r"\blocate\b|"
    r"标记(?![^。！？\n]{0,40}(?:为|成|已读|未读|星标|完成))|标一下|"
    r"\bmark\b(?![^\n]{0,60}\b(?:as|read|unread|complete|done|spam)\b)"
)
_WHERE_ZH = r"(?:在哪(?:里|儿|个位置)?|在什么位置)(?:呢|呀|啊)?[？?。！!\s]*$"
_WHERE_EN = r"where (?:is|are)|where's"
_LOCATION_QUESTION = re.compile(rf"{_WHERE_ZH}|\b(?:{_WHERE_EN})\b", re.I)
_TEXT_ONLY = re.compile(r"只(?:用|要|需)?(?:文字|口头|描述|告诉我)|\b(?:text only|verbally|in words)\b", re.I)
_ZH_PROHIBITION = (
    r"(?:[别別]|不要|不[许許]|不必|禁止|[请請]勿)\s*(?:再\s*)?"
    r"(?:(?:去|[帮幫]我|直接|[实實][际際])\s*)?"
)
_READ_ONLY = re.compile(
    rf"^(?:(?:[请請]|你|麻[烦煩]|先)\s*)*{_ZH_PROHIBITION}(?:[点點]|按)"
    rf"|{_ZH_PROHIBITION}(?:[点點][击擊]|[点點]按|操作|[动動]鼠[标標]|[输輸]入|[键鍵]入|修改|[执執]行)"
    r"|^(?:please\s+)?(?:do not|don['’]t|never)\s+(?:actually\s+)?(?:press|hit|tap|enter|input)\b"
    r"|^(?:(?:请|麻烦|帮我|只需|只要|只|你能|能不能|给我|在屏幕上)\s*)*"
    rf"(?:(?:把|将).{{1,100}}?)?(?:{_MARK}|标注|标出|圈出|圈一下|指出|指给我看|指一下|告诉我.{{0,100}}在哪|高亮|只读)"
    rf"|{_WHERE_ZH}"
    r"|^(?:(?:please|just|only|can you|could you)\s+)*"
    rf"(?:{_MARK}|annotate|highlight|point (?:out|to)|circle|show me where|{_WHERE_EN}|read[ -]only)\b"
    r"|\b(?:do not|don['’]t|never|without)\s+(?:actually\s+)?(?:click|type|move|interact|operate|edit)\w*\b",
    re.IGNORECASE,
)

_REPAIR = re.compile(
    r"(?:等等|等一下|等一等|不[对對]|说错了|改成|改为|换成|更正为|算了|还是"
    r"|\b(?:wait|no|actually|instead|on second thought|i mean|make that|change (?:it|that) to)\b)"
    r"[\s，。！？、；：,.!?:;…—\ufe50\ufe51\ufe52\ufe54\ufe56\ufe57-]*",
    re.I,
)

_LOCATE = re.compile(
    rf"{_MARK}|指出|指给我看|指一下|圈出|圈一下|标出|标注|高亮|\b(point out|point to|annotate|highlight|circle|show me where)\b",
    re.I,
)
_MULTIPLE = re.compile(r"和|两个|多个|所有|各个|分别|然后|再|并且|都|、|\b(and|then|both|each|all|every|icons|buttons|items)\b", re.I)
_CANCEL_MARK = re.compile(
    r"(?:跳过|取消|不用|无需|别|不要|停止)(?:再)?(?:定位|标记|标一下|标注|高亮|圈出|标出)"
    r"|\b(?:skip|cancel|stop|no|don't|do not)\s+(?:(?:the|that|any)\s+)?"
    r"(?:annotations?|annotating|annotate|mark|marking|highlights?|highlighting)\b",
    re.I,
)
_GUIDE_INSTRUCTION = (
    "Read-only task. Locate the requested item using an annotation or answer the user. "
    "Do not click, move the pointer, type, launch apps or change the desktop. "
    "Nothing the user replies can lift this, so never offer to act or ask to proceed. If the request needs an action, "
    "annotate where the user should do it, say what to do there, then report done. Ask only if the target is unclear."
)


def _instruction(text: str) -> tuple[str, int]:
    """Mask literals for scope checks and keep correction offsets in the original text."""
    masked = _LITERAL.sub(lambda m: "\ufffc" * len(m[0]), text)
    start = 0
    for cue in _REPAIR.finditer(masked):
        if _READ_ONLY.match(masked[cue.end():cue.end() + 256]):
            start = cue.end()
    return masked, start


@dataclass(frozen=True)
class TaskScope:
    read_only: bool = False
    single_location: bool = False
    location_question: bool = False

    def restrict(self, user_text: str) -> TaskScope:
        instruction, start = _instruction(user_text)
        if self.read_only and _CANCEL_MARK.search(instruction):
            return TaskScope(read_only=True, single_location=False)
        request = instruction[start:].strip()
        if _READ_ONLY.search(request):
            if _TEXT_ONLY.search(request):
                return TaskScope(read_only=True, single_location=False)
            single = not _MULTIPLE.search(request)
            marker = single and bool(_LOCATE.search(request))
            question = single and not marker and bool(_LOCATION_QUESTION.search(request))
            return TaskScope(read_only=True, single_location=marker, location_question=question)
        if (self.single_location or self.location_question) and _MULTIPLE.search(instruction):
            return TaskScope(read_only=True)
        if self.read_only:
            return self
        return self

    def planning_text(self, text: str) -> str:
        """Keep withdrawn actions out of the plan without changing the user-facing task."""
        if self.read_only:
            instruction, start = _instruction(text)
            if start and _LOCATE.search(instruction, start):
                return text[start:].strip()
        return text

    def metadata(self) -> dict[str, bool]:
        if self.read_only:
            return {"read_only": True, "requires_annotation": self.single_location}
        return {}

    def instructions(self, custom: str) -> str:
        if not self.read_only:
            return custom
        if self.single_location:
            return (custom.rstrip() + "\nRead-only task. Annotate the single requested target on screen. "
                    "If it is not identifiable, ask the user. Do not operate the desktop or report done.").strip()
        return (custom.rstrip() + "\n" + _GUIDE_INSTRUCTION).strip()

    def propose(self, action: Action, size: tuple[int, int]) -> Action:
        if self.read_only:
            return downgrade_for_guide(action, screen_size=size)
        return action
