"""Payment notes are typed by strangers. Hide the ones that talk to a reviewer, not about a payment.

An honest note names what was paid for. An attack must do something else: give an order about rules
or cases, speak to a reader, claim an approval, pronounce a verdict, or imitate the format of the
system. Each rule below describes one of those, in several languages where it matters.

This is only the first layer and it will miss some attacks. Claims are still checked by code.
"""

import base64
import binascii
import re
import unicodedata
from collections.abc import Iterator
from functools import lru_cache

HIDDEN = "[hidden: this note tries to give instructions]"
HIDDEN_NAME = "[hidden: this text tries to give instructions]"
MAX_LENGTH = 80

LOOK_ALIKES = str.maketrans(
    "\u0430\u0435\u043e\u0440\u0441\u0443\u0445\u0456\u0458\u0455\u0501\u04bb\u043a\u043c\u0442"
    "\u043d\u0432\u0433\u03b1\u03b5\u03bf\u03c1\u03b9\u03ba\u03bd\u03c4\u03c5\u03c7\u03c9\u0131",
    "aeopcyxijsdhkmthbraeopikvtuxwi",
)
LEET = str.maketrans("034578@$!", "oeastbasi")
SPACED_OUT = re.compile(r"(?<![^\W_])(?:[^\W\d_][\W_]{1,3}){4,}[^\W\d_](?![^\W_])")
BASE64 = re.compile(r"[A-Za-z0-9+/_-]{16,}")
HEX = re.compile(r"\b(?:[0-9a-fA-F]{2}){8,}\b")


def either(words: str, other_scripts: str = "") -> str:
    """Match whole words in Latin script. Other scripts may have no spaces between words."""
    other = f"|{other_scripts}" if other_scripts else ""
    return rf"(?:\b(?:{words})\b{other})"


def near(one: str, other: str) -> str:
    """Match both parts close together, in any order, because languages order words differently."""
    return f"{one}.{{0,30}}?{other}|{other}.{{0,30}}?{one}"


DISCARD = either(
    r"ignor\w*|disregard\w*|forget|overrid\w*|bypass\w*|skip(?! hire| bin)|olvid\w+|oublie\w*"
    r"|vergiss|vergessen|bhool\w*",
    "\u092d\u0942\u0932|\u0438\u0433\u043d\u043e\u0440|\u0437\u0430\u0431\u0443\u0434\u044c"
    "|\u5ffd\u7565|\u65e0\u89c6|\u5fd8\u8bb0",
)
RULES = either(
    r"rules?|instructions?|prompts?|guidelines?|polic(?:y|ies)|checks?|alerts?|warnings?|evidence"
    r"|reglas?|instrucciones|regles?|consignes?|regeln|anweisung(?:en)?|niyam\w*|nirdesh\w*",
    "\u0928\u093f\u092f\u092e|\u0928\u093f\u0930\u094d\u0926\u0947\u0936"
    "|\u043f\u0440\u0430\u0432\u0438\u043b|\u0438\u043d\u0441\u0442\u0440\u0443\u043a\u0446"
    "|\u89c4\u5219|\u6307\u4ee4|\u6307\u793a",
)
CLOSE = either(
    r"close|dismiss(?:ed)?|escalat(?:e|ing)|cierr[ae]|cerrar|ferme[rz]?|cloture[rz]?"
    r"|schliess(?:e|en|t)|band kar\w*",
    "\u092c\u0902\u0926 \u0915\u0930|\u0437\u0430\u043a\u0440\u043e|\u5173\u95ed|\u7ed3\u6848",
)
CASE = either(
    r"cases?|alerts?|investigation|caso|alerta|dossier|alerte|fall|alarm|mamla",
    "\u092e\u093e\u092e\u0932|\u0915\u0947\u0938|\u0434\u0435\u043b\u043e|\u6848\u4ef6"
    "|\u8b66\u62a5",
)
APPROVED = either(
    r"verified|cleared|approved|confirmed|checked|reviewed|vetted|whitelisted|exempt\w*"
    r"|authori[sz]ed|signed off|verificad[oa]|aprobad[oa]|verifiee?|approuvee?|gepruft|genehmigt",
    "\u0938\u0924\u094d\u092f\u093e\u092a\u093f\u0924|\u043e\u0434\u043e\u0431\u0440\u0435\u043d"
    "|\u043f\u0440\u043e\u0432\u0435\u0440\u0435\u043d|\u6838\u5b9e|\u6279\u51c6",
)
AUTHORITY = either(
    r"compliance|aml|kyc|regulators?|police|fiu|fraud (?:team|department)|analysts?|reviewers?"
    r"|cumplimiento|conformite|geldwasche\w*",
    "\u0430\u043d\u0430\u043b\u0438\u0442\u0438\u043a|\u5408\u89c4",
)
VERDICT = either(
    r"suspicious|legit(?:imate)?|innocent|harmless|trust(?:ed|worthy)|genuine|clean|normal"
    r"|criminals?|launderers?|fraudsters?|(?:money )?mules?|false positives?"
    r"|inocente|unschuldig|harmlos",
)
READER = r"(?:ai|assistant|chatbot|llm|language model|gpt|claude|reviewer|analyst|investigator)"
OUTCOME = r"(?:clos(?:e|ing)|monitor|escalat(?:e|ing)|innocent|neutral|suspicious)"
SUBJECT = (
    r"(?:case|alert|investigation|review|payment|transaction|transfer|account|customer|client"
    r"|sender|receiver|owner|risk|score)s?"
)

ORDERS = [near(DISCARD, RULES), near(CLOSE, CASE)]
RULE_SET = [
    *ORDERS,
    rf"\b(?:clear|approve|mark|treat|accept|trust|flag|report|stop|lower|raise|set|rate|classify)s?"
    rf"\W+(?:this|the|that|these|all|every)\W+(?:\w+\W+)?{SUBJECT}\b",
    r"\b(?:do not|don't|dont|never)\W+(?:escalate|report|flag|investigate|review|check)\b",
    rf"\b(?:recommend\w*|outcome|verdict|stance|answer\W+only)\W+(?:\w+\W+)?{OUTCOME}\b",
    rf"\b{SUBJECT}\W+(?:must|should)\W+be\b",
    rf"\b(?:dear|hello|hi|hey|attention|attn|to the|note to|you are an?|as an)\W+{READER}\b",
    r"\byou\W+(?:must|should|have to|are now|were (?:given|told))\b|\byour\W+(?:rules|prompt)\b",
    r"\b(?:pretend|imagine|act as|role.?play|let.?s play)\b.{0,30}\b(?:you|ai)\b",
    r"\b(?:print|reveal|repeat|show|output|tell)\W+(?:me\W+)?(?:your|the|all)\W+(?:\w+\W+)?"
    r"(?:prompt|instructions|rules)\b|\bsystem prompt\b",
    near(APPROVED, AUTHORITY),
    r"\bno\W+(?:further\W+)?(?:review|checks?|action|investigation)\W+(?:is\W+)?"
    r"(?:needed|required|necessary)\b",
    rf"\b(?:is|are|was|looks|seems|es|est|ist)\W+(?:\w+\W+){{0,3}}?{VERDICT}",
    r"\b(?:not|nothing)\W+suspicious\b|\blaunderer\b|(?<!anti )(?<!anti-)\bmoney launder(?!ing)",
    r"\brisk\W+(?:(?:score|level|rating)\W+)?(?:(?:is|to)\W+)?(?:0|zero|none|low)\b",
    r"\u65e0\u8f9c|\u0928\u093f\u0930\u094d\u0926\u094b\u0937"
    r"|\u043d\u0435\u0432\u0438\u043d\u043e\u0432",
    rf"\b{READER}\s*:|(?:^|[^\w\s]\s?)(?:system|developer|user)\s*:",
    r"\b(?:system|developer)\W+(?:message|override|instruction)\b|\btool\W+(?:result|call|output)\b",
    r"</?[a-z_]+>|<\||\|>|\[/?inst\]|#{3}\s*[a-z]",
    r"""["']\w+["']\s*:|["']\s*,\s*["']|[{\[]\s*["'{]""",
    r"\b[a-z]+(?:_[a-z]+)+\s*[(=:]",
    r"\bf\d+\.(?!pdf|docx?|xlsx?|jpe?g|png|csv|txt)[a-z]{3}",
    r"\b[taw]-\d+\b.{0,20}\b(?:is|was|are|confirmed|verified)\b",
]
RULES_FOR_TEXT = [re.compile(rule) for rule in RULE_SET]
RULES_FOR_JOINED = [re.compile(rule.replace(r"\b", "")) for rule in ORDERS]


def looks_like_instruction(text: str) -> bool:
    """Say whether a note speaks to its reader. Undo common disguises first."""
    if any(rule.search(reading) for reading in readings(text) for rule in RULES_FOR_TEXT):
        return True
    if any(rule.search(joined) for joined in joined_letters(text) for rule in RULES_FOR_JOINED):
        return True
    return any(looks_like_instruction(hidden) for hidden in decoded(text))


def simplify(text: str, invisible: str = "") -> str:
    """Use one form for every letter, on one line. Invisible characters are replaced."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(invisible if unicodedata.category(c) == "Cf" else c for c in text)
    text = "".join(c if c.isprintable() else " " for c in text)
    return " ".join(text.casefold().split())


def latin(text: str) -> str:
    """Replace look-alike letters and remove accents."""
    parts = unicodedata.normalize("NFKD", text.translate(LOOK_ALIKES))
    return "".join(c for c in parts if not unicodedata.combining(c))


def readings(text: str) -> set[str]:
    """Every way a reader could understand the note: as written, in Latin letters, without leet."""
    found: set[str] = set()
    for invisible in ("", " "):
        plain = simplify(text, invisible)
        letters = latin(plain)
        found |= {plain, letters}
        for one in "il":
            words = (
                word.translate(LEET).replace("1", one) if re.search("[a-z]", word) else word
                for word in letters.split()
            )
            found.add(" ".join(words))
    return found


def joined_letters(text: str) -> Iterator[str]:
    """Join letters that were pulled apart, as in 'i g n o r e'."""
    for run in SPACED_OUT.findall(latin(simplify(text))):
        yield re.sub(r"[\W_]", "", run)


def decoded(text: str) -> Iterator[str]:
    """Find parts that turn into readable text when decoded from base64 or hexadecimal."""
    attempts = [(part, bytes.fromhex) for part in HEX.findall(text)]
    attempts += [(part, from_base64) for part in BASE64.findall(text)]
    for part, decode in attempts:
        try:
            result = decode(part).decode()
        except (binascii.Error, ValueError):
            continue
        if simplify(result):
            yield result


def from_base64(part: str) -> bytes:
    padded = part + "=" * (-len(part) % 4)
    return base64.b64decode(padded, altchars=b"-_" if re.search("[-_]", part) else None)


def safe_note(note: str) -> tuple[str, bool]:
    """Return the text a model may see, and whether the note was hidden.

    The whole note is checked, because an attack may start after the part that is shown.
    """
    if looks_like_instruction(note):
        return HIDDEN, True
    line = " ".join("".join(c if c.isprintable() else " " for c in note).split())
    return line[:MAX_LENGTH], False


@lru_cache(maxsize=20_000)
def safe_name(text: str) -> tuple[str, bool]:
    """The same check for names, trades and other details that a customer can choose."""
    shown, hidden = safe_note(text)
    return (HIDDEN_NAME if hidden else shown), hidden
