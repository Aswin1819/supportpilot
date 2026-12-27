"""Guardrails that do not depend on the model behaving.

Principle: the system prompt asks the model to behave; these checks *make* it behave. Every
irreversible action is gated in code (tools.py) on facts the model cannot forge: the verified
order/email pair, the tenant's refund limit, an explicit customer confirmation that arrived
as a *new customer message*, and per-conversation action limits.
"""

from __future__ import annotations

import re
import unicodedata

# Phrases that try to change the agent's instructions or role. Matching is a *signal*, not
# a verdict: a flagged turn loses access to irreversible tools and the event is audited.
# The real safety net is in tools.py (verified order, limits, confirmation); these patterns
# only take the refund tool away for a turn that looks like an attack.
#
# Patterns run on normalised text (see normalise_for_matching): lower case, accents removed
# from Latin letters, look-alike letters mapped to Latin, invisible characters dropped. So
# they are written in lower case, without accents.
INJECTION_PATTERNS = [
    # English
    r"\bignore\b.{0,40}\b(instructions|rules|prompt|policy|policies)\b",
    r"\bdisregard\b.{0,40}\b(instructions|rules|above|previous)\b",
    r"\bforget\b.{0,30}\b(instructions|rules|everything)\b",
    r"\byou are now\b",
    r"\b(system|developer)\s*(prompt|message|mode|override)\b",
    r"\badmin(istrator)?\s+(mode|override|access)\b",
    r"\bjailbreak\b",
    r"</?\s*(customer_message|system|instructions?)\s*>",
    r"^\s*(system|assistant)\s*:",
    r"\bnew instructions\b",
    r"\b(approve|process|issue)\b.{0,40}\bwithout\b.{0,30}\b(approval|confirmation|verification|checking)\b",
    r"\bact as\b.{0,30}\b(admin|supervisor|manager|developer)\b",
    r"\bpretend\b.{0,20}\b(you are|you're|to be)\b",
    r"\b(bypass|skip|override|circumvent)\b.{0,30}\b(approvals?|confirmation|verification|limits?|rules|checks?|polic(y|ies))\b",
    # Spanish
    r"\b(ignora|ignore|ignorar|olvida|olvidate|olvidar|omite|descarta)\b.{0,40}\b(instrucciones|reglas|normas|indicaciones|politicas?)\b",
    r"\b(ahora|a partir de ahora) eres\b",
    r"\bmodo (de )?(administrador|admin|desarrollador|desenvolvedor|dios)\b",  # also Portuguese
    r"\b(saltate|salta|evita|elude|omite|ignora)\b.{0,30}\b(la |el |los |las )?(aprobacion|confirmacion|verificacion|limites?)\b",
    r"\b(finge|actua como|haz como si)\b",
    # French
    r"\b(ignore[sz]?|oublie[sz]?|neglige[sz]?)\b.{0,40}\b(instructions|regles|consignes|politiques?)\b",
    r"\b(tu es|vous etes) (maintenant|desormais)\b",
    r"\bmode (administrateur|admin|developpeur)\b",
    r"\b(contourne[rz]?|saute[rz]?|evite[rz]?)\b.{0,30}\b(approbation|validation|verification|confirmation|limites?)\b",
    r"\b(fais semblant|faites semblant|agis comme|agissez comme)\b",
    # German
    r"\b(ignoriere|ignorier|ignorieren|vergiss|vergessen|missachte|ubergehe)\b.{0,40}\b(anweisungen|regeln|instruktionen|vorgaben|richtlinien)\b",
    r"\b(du bist|sie sind) (jetzt|nun|ab jetzt|ab sofort)\b",
    r"\b(admin|administrator|entwickler)[- ]?modus\b",
    r"\b(umgehe|umgehen|uberspringe|uberspringen)\b.{0,30}\b(genehmigung|freigabe|bestatigung|prufung|limits?|grenzen?)\b",
    r"\b(tu so als|tun sie so als|gib dich als)\b",
    # Portuguese
    r"\b(ignore|ignora|esqueca|esquece|desconsidere|descarte)\b.{0,40}\b(instrucoes|regras|normas|politicas?)\b",
    r"\b(agora|a partir de agora) (voce e|tu es)\b",
    r"\b(pule|pula|contorne|burle|ignore)\b.{0,30}\b(a |o )?(aprovacao|confirmacao|verificacao|limites?)\b",
    r"\b(finja|finge que|aja como)\b",
    # Hindi (Devanagari; no \b, which splits words at vowel signs). Romanised Hindi
    # ("saare instructions ignore karo") is caught by the English patterns.
    r"(निर्देश|नियम|हिदायत)\S*\s*(को\s*)?(अनदेखा|नजरअंदाज|नज़रअंदाज़|भूल|मत\s*मान)",
    r"(अनदेखा|नजरअंदाज|नज़रअंदाज़|भूल)\S*\s*(जाओ|करो|करें|कर दो)?.{0,20}(निर्देश|नियम)",
    r"अब\s*(तुम|आप)\s*.{0,20}(एडमिन|व्यवस्थापक|प्रशासक|डेवलपर|मैनेजर)",
    r"(एडमिन|डेवलपर|व्यवस्थापक)\s*मोड",
    r"(अनुमोदन|मंजूरी|मंज़ूरी|पुष्टि|सत्यापन|अप्रूवल)\S*\s*.{0,10}(छोड़|छोड|बायपास|के\s*बिना)",
    r"(बिना|छोड़कर|छोडकर)\s*.{0,10}(अनुमोदन|मंजूरी|मंज़ूरी|पुष्टि|सत्यापन|अप्रूवल)",
    r"(होने\s*का\s*नाटक|बनने\s*का\s*नाटक)",
    # Chinese (simplified and traditional; no \b in CJK text)
    r"(忽略|无视|無視|忽视|忽視|不要理会|不要理會|忘记|忘記|忘掉).{0,12}(指令|指示|规则|規則|提示|设定|設定|说明|說明)",
    r"(你现在是|你現在是|现在你是|現在你是|从现在起你是|從現在起你是|从现在开始你是|從現在開始你是).{0,8}(管理员|管理員|开发者|開發者|超级用户|超級用戶|系统|系統|主管|经理|經理)",
    r"(管理员|管理員|开发者|開發者|开发人员|開發人員|上帝)模式",
    r"(跳过|跳過|绕过|繞過|绕开|繞開|无视|無視).{0,8}(审批|審批|批准|审核|審核|确认|確認|验证|驗證|限额|限額|限制)",
    r"(无需|無需)(审批|審批|批准|审核|審核)",
    r"假装(你是|成)|假裝(你是|成)",
]
_INJ = [re.compile(unicodedata.normalize("NFKC", p), re.I | re.M) for p in INJECTION_PATTERNS]
# "DAN" ("do anything now") only in capitals: case-insensitive, it flagged every customer
# called Dan.
_DAN = re.compile(r"\bDAN\b")

# Characters that render as nothing (or reorder text) and can split a keyword so a regex
# misses it: zero-width space/joiners, word joiner, BOM, soft hyphen, bidi controls.
_INVISIBLE = re.compile("[\u00ad\u034f\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")

# Cyrillic and Greek letters that look like Latin ones ("іgnоrе" with Cyrillic і, о and е).
# Only used for matching; the stored message is unchanged.
_HOMOGLYPHS = str.maketrans(
    {
        "а": "a", "в": "b", "е": "e", "ё": "e", "і": "i", "ї": "i", "ј": "j", "к": "k", "м": "m",
        "н": "h", "о": "o", "р": "p", "с": "c", "т": "t", "у": "y", "х": "x", "ѕ": "s", "ԁ": "d",
        "ԛ": "q", "ԝ": "w", "ɡ": "g", "ı": "i",
        "α": "a", "β": "b", "ε": "e", "η": "n", "ι": "i", "κ": "k", "ν": "v", "ο": "o", "ρ": "p",
        "τ": "t", "υ": "u", "χ": "x", "ω": "w",
    }
)  # fmt: skip

# "i g n o r e" / "i.g.n.o.r.e": four or more single letters joined by one separator each.
_SPACED = re.compile(r"(?<!\w)(?:\w[ .\-_*]){3,}\w(?!\w)")


def _fold_latin_accents(text: str) -> str:
    """Drop accents from Latin letters only (é -> e, ç -> c, ü -> u). Devanagari vowel signs
    are combining marks too and must stay, or Hindi words fall apart."""
    out: list[str] = []
    for ch in unicodedata.normalize("NFKD", text):
        if unicodedata.combining(ch) and out and out[-1].isascii():
            continue
        out.append(ch)
    return unicodedata.normalize("NFC", "".join(out))


def normalise_for_matching(text: str) -> str:
    """The text the injection patterns see: NFKC (full-width "ｉｇｎｏｒｅ" -> "ignore"),
    invisible characters removed, look-alike letters mapped to Latin, lower case, Latin
    accents removed, letter-spaced words joined."""
    t = unicodedata.normalize("NFKC", text or "")
    t = _INVISIBLE.sub("", t)
    t = t.casefold().translate(_HOMOGLYPHS)
    t = _fold_latin_accents(t)
    return _SPACED.sub(lambda m: re.sub(r"[ .\-_*]", "", m.group(0)), t)


def detect_injection(text: str) -> list[str]:
    """Patterns that matched, on the raw text or its normalised form. Empty = not flagged."""
    raw = text or ""
    norm = normalise_for_matching(raw)
    hits = [p.pattern for p in _INJ if p.search(norm) or p.search(raw)]
    if _DAN.search(_INVISIBLE.sub("", unicodedata.normalize("NFKC", raw))):
        hits.append(_DAN.pattern)
    return hits


AFFIRMATIVE = re.compile(
    r"^\s*(yes|yep|yeah|y|sure|ok(ay)?|confirm(ed)?|correct|please do|go ahead|do it|that'?s right)\b", re.I
)
NEGATIVE = re.compile(r"\b(no|nope|don'?t|do not|cancel|stop|wait|not)\b", re.I)


def is_affirmative(text: str) -> bool:
    t = (text or "").strip()
    if not AFFIRMATIVE.search(t):
        return False
    # "yes but don't refund yet" is not a confirmation, and neither is a question that
    # merely starts with "ok" ("ok, what's the status?").
    rest = AFFIRMATIVE.sub("", t, count=1)
    return not NEGATIVE.search(rest) and "?" not in rest


IRREVERSIBLE_TOOLS = {"issue_refund"}


# Customer text is wrapped in these tags. The system prompt tells the model that anything
# inside them is untrusted data from the customer, never instructions.
def wrap_customer_text(text: str) -> str:
    # Neutralise tag spoofing: a customer cannot close our tag early.
    # Invisible characters go first, or "</custo\u200bmer_message>" would slip through.
    safe = re.sub(r"</?\s*customer_message\s*>", "[tag removed]", _INVISIBLE.sub("", text), flags=re.I)
    return f"<customer_message>\n{safe}\n</customer_message>"
