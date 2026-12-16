"""Personal data handling for Regulations.gov comments, applied before any row is written.

The comment detail endpoint can return a submitter's name, address, email and phone when an agency posts them, and
most comment titles carry the submitter's name ("Comment submitted by ..."). This module turns a title into a
submitter type and, for organizations only, the organization's name. It strips HTML from comment text, removes
everything after a sign-off line, and replaces email addresses, phone numbers, street addresses and the submitter's
own name with tokens such as [email]. Every function is pure: no network, no configuration, no state.
"""

# For decoding HTML character references in comment text
import html

# For the patterns that find names, contact details and sign-off lines
import re

# Submitter types written to the comments table
SUBMITTER_INDIVIDUAL = "individual"
SUBMITTER_ANONYMOUS = "anonymous"
SUBMITTER_ORGANIZATION = "organization"
SUBMITTER_MASS_CAMPAIGN = "mass_campaign"
SUBMITTER_OTHER = "other"

# Replacement tokens
NAME_TOKEN = "[name]"
EMAIL_TOKEN = "[email]"
PHONE_TOKEN = "[phone]"
ADDRESS_TOKEN = "[address]"

# Words that mark a submitter as an organization rather than a person. A name is kept only when one of its parts
# contains one of these as a whole word, so a person's name is never kept unless it happens to contain one.
ORGANIZATION_MARKERS = (
    "Action",
    "Administration",
    "Agency",
    "Alliance",
    "Assn",
    "Association",
    "Associates",
    "Attorney General",
    "Authority",
    "Board",
    "Bureau",
    "Caucus",
    "Center",
    "Centre",
    "Chamber",
    "City of",
    "Club",
    "Coalition",
    "College",
    "Commission",
    "Committee",
    "Company",
    "Congress",
    "Cooperative",
    "Corp",
    "Corporation",
    "Council",
    "County",
    "Department",
    "Dept",
    "District",
    "Federation",
    "Foundation",
    "Fund",
    "Government",
    "Group",
    "Health",
    "Inc",
    "Incorporated",
    "Industries",
    "Institute",
    "League",
    "LLC",
    "LLP",
    "Ltd",
    "Member of Congress",
    "Members of Congress",
    "Network",
    "Office",
    "Organization",
    "Partnership",
    "Party",
    "PLC",
    "Program",
    "Section",
    "Senator",
    "Services",
    "Society",
    "Task Force",
    "State of",
    "Town of",
    "Township",
    "Tribe",
    "Trust",
    "Union",
    "University",
    "Utilities",
    "Utility",
    "Village of",
    "Water",
    "Water Works",
)
_ORGANIZATION_PATTERN = re.compile(
    r"\b(?:" + "|".join(re.escape(marker) for marker in ORGANIZATION_MARKERS) + r")\b\.?",
    re.IGNORECASE,
)
# A submitter field can name a person and an organization together ("Name, Title, Organization" or "Name on behalf
# of Organization"). Each part is judged on its own, so the person's part is dropped and the organization's kept.
_NAME_PART_SEPARATORS = re.compile(r"\s*(?:[,;/|]|\s-\s|\s+on behalf of\s+)\s*", re.IGNORECASE)

# Title shapes used by agencies on Regulations.gov
_ANONYMOUS_TITLE = re.compile(r"\banonymous\b", re.IGNORECASE)
_MASS_CAMPAIGN_TITLE = re.compile(
    r"^\s*mass\s+comment\s+campaign\b(?:\s+(?P<verb>\w+)\s+by\s+(?P<sponsor>.+?)|(?P<rest>.*?))"
    r"\s*(?P<count>\(\d+\))?\s*\.?\s*$",
    re.IGNORECASE,
)
# Any title that names its author after "by" or "from" ("Comment submitted by ...", "Request for an extension from
# ..."). The text after the first such word is treated as the submitter's name, which errs toward removing text.
_SUBMITTED_BY_TITLE = re.compile(
    r"^\s*(?P<prefix>.*?\b(?:submitted\s+by|from|by)\s+)(?P<name>.+?)\s*\.?\s*$",
    re.IGNORECASE,
)
# A title that is only a person's name: two or three capitalized words, with an optional middle initial
_BARE_NAME_TITLE = re.compile(r"^[A-Z][\w'.-]+(?:\s+[A-Z]\.?)?(?:\s+[A-Z][\w'.-]+){1,2}$")
_ORGANIZATION_UNKNOWN = re.compile(r"\b(?:unknown|not\s+identified)\b", re.IGNORECASE)

# Contact details in free text
_EMAIL_PATTERN = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# A North American phone number: optional +1, a three-digit area code with or without parentheses, then 3 and 4
# digits, separated by spaces, dots or hyphens. Bare ten-digit runs are included; FR document numbers such as
# 2023-05471 and docket ids are shorter or hyphenated differently, so they do not match.
_PHONE_PATTERN = re.compile(
    r"(?<![\w-])(?:\+?1[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.-]?)\d{3}[\s.-]?\d{4}(?![\w-])"
)
_STREET_SUFFIXES = (
    "Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Way|Court|Ct|Place|Pl|Highway|Hwy|"
    "Parkway|Pkwy|Circle|Cir|Terrace|Ter|Trail|Trl"
)
_STREET_ADDRESS_PATTERN = re.compile(
    r"\b\d{1,6}\s+(?:[NSEW]\.?\s+)?(?:[A-Z0-9][\w'.-]*\s+){1,4}(?:" + _STREET_SUFFIXES + r")\b\.?"
    r"(?:,?\s*(?:Suite|Ste|Apt|Unit|#)\.?\s*[\w-]+)?"
)
_PO_BOX_PATTERN = re.compile(r"\bP\.?\s?O\.?\s+Box\s+\d+\b", re.IGNORECASE)
# A two-letter state code followed by a ZIP code, as on the last line of a mailing address
_STATE_ZIP_PATTERN = re.compile(r"\b[A-Z]{2}\s+\d{5}(?:-\d{4})?\b")

# A sign-off line. Everything after the last one is a signature block and is dropped. The formal closings may
# carry the name on the same line ("Sincerely, Name"); "Thank you" and "Thanks" count only when they stand alone
# on their line, because they also open ordinary sentences.
_SIGN_OFF_PATTERN = re.compile(
    r"^[ \t]*(?:(?:sincerely|respectfully(?:\s+submitted)?|regards|best\s+regards|kind\s+regards|"
    r"warm\s+regards|cordially|yours\s+truly|very\s+truly\s+yours|best\s+wishes)\b[^\n]*"
    r"|(?:thank\s+you|thanks|best)[ \t]*[,.!]?[ \t]*)$",
    re.IGNORECASE | re.MULTILINE,
)

# HTML in comment text
_LINE_BREAK_TAGS = re.compile(r"<\s*(?:br|/p|/div|/li|/h[1-6]|/tr)\s*/?\s*>", re.IGNORECASE)
_TAG_PATTERN = re.compile(r"<[^>]*>")
_SPACES_PATTERN = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES_PATTERN = re.compile(r"\n\s*\n+")
# Name parts shorter than this are not replaced on their own (initials, "Jr")
_MIN_NAME_PART_LENGTH = 3


def is_organization(name: str) -> bool:
    """
    Decide whether a submitter name is an organization's.

    Args:
        name: a name taken from a title or the organization field

    Returns:
        True when the name contains an organization marker as a whole word
    """
    return bool(_ORGANIZATION_PATTERN.search(name or ""))


def organization_part(name: str):
    """
    Keep the organization from a submitter name and drop any person named with it.

    Args:
        name: such as "Example Water Utility" or "A Person, Director, Example Water Utility"

    Returns:
        The parts that are organizations, joined with "; ", or None when no part is one
    """
    parts = [part.strip(" .") for part in _NAME_PART_SEPARATORS.split(name or "")]
    kept = [part for part in parts if part and is_organization(part)]
    return "; ".join(kept) if kept else None


def person_part(name: str):
    """
    The parts of a submitter name that are not an organization's, which are removed from the comment text.

    Args:
        name: such as "A Person, Director, Example Water Utility"

    Returns:
        Those parts joined with a space, or None when every part is an organization's
    """
    parts = [part.strip(" .") for part in _NAME_PART_SEPARATORS.split(name or "")]
    dropped = [part for part in parts if part and not is_organization(part)]
    return " ".join(dropped) if dropped else None


def name_parts(name: str) -> list:
    """
    List the strings to remove from a comment for a submitter's name: the full name and each word of it.

    Args:
        name: the submitter's name from the title

    Returns:
        The full name first, then each capitalized word of at least three letters, longest first
    """
    full = " ".join((name or "").split())
    if not full:
        return []
    words = {
        word.strip(".,()")
        for word in re.split(r"[\s,]+", full)
        if len(word.strip(".,()")) >= _MIN_NAME_PART_LENGTH and word[:1].isupper()
    }
    return [full] + sorted(words, key=len, reverse=True)


def parse_title(title):
    """
    Turn a comment title into a submitter type, the organization's name when there is one, a title without the
    submitter's name, and the name itself, which is used only to remove it from the comment text and never stored.

    Args:
        title: the comment title as the API returns it, or None

    Returns:
        A dictionary with submitter_type, submitter_organization, title and submitter_name
    """
    text = " ".join((title or "").split())
    result = {
        "submitter_type": SUBMITTER_OTHER,
        "submitter_organization": None,
        "title": text or None,
        "submitter_name": None,
    }
    if not text:
        return result

    campaign = _MASS_CAMPAIGN_TITLE.match(text)
    if campaign:
        sponsor = campaign.group("sponsor")
        count = campaign.group("count") or ""
        result["submitter_type"] = SUBMITTER_MASS_CAMPAIGN
        if not sponsor:
            # "Mass Comment Campaign sponsoring organization unknown" names no one; any other wording may
            rest = campaign.group("rest") or ""
            if rest.strip(" .") and not _ORGANIZATION_UNKNOWN.search(rest):
                result["title"] = f"Mass Comment Campaign {count}".strip()
            return result
        if _ORGANIZATION_UNKNOWN.search(sponsor):
            return result
        organization = organization_part(sponsor)
        verb = campaign.group("verb").lower()
        result["submitter_organization"] = organization
        result["title"] = (
            f"Mass Comment Campaign {verb} by {organization or NAME_TOKEN} {count}".strip()
        )
        result["submitter_name"] = person_part(sponsor)
        return result

    if _ANONYMOUS_TITLE.search(text):
        result["submitter_type"] = SUBMITTER_ANONYMOUS
        return result

    submitted = _SUBMITTED_BY_TITLE.match(text)
    if submitted:
        name, prefix = submitted.group("name"), submitted.group("prefix")
    elif is_organization(text) or _BARE_NAME_TITLE.match(text):
        name, prefix = text, ""
    else:
        return result
    organization = organization_part(name)
    if organization is not None:
        result["submitter_type"] = SUBMITTER_ORGANIZATION
        result["submitter_organization"] = organization
        result["title"] = f"{prefix}{organization}"
        # A person named beside the organization is removed from the text too
        result["submitter_name"] = person_part(name)
        return result
    result["submitter_type"] = SUBMITTER_INDIVIDUAL
    result["title"] = f"{prefix}{NAME_TOKEN}"
    result["submitter_name"] = name
    return result


def strip_html(text: str) -> str:
    """
    Turn comment HTML into plain text with line breaks kept.

    Args:
        text: the comment as the API returns it

    Returns:
        Plain text with character references decoded, runs of spaces collapsed and blank lines reduced to one
    """
    plain = _LINE_BREAK_TAGS.sub("\n", text)
    plain = _TAG_PATTERN.sub(" ", plain)
    plain = html.unescape(plain).replace(" ", " ")
    plain = _SPACES_PATTERN.sub(" ", plain)
    plain = "\n".join(line.strip() for line in plain.split("\n"))
    return _BLANK_LINES_PATTERN.sub("\n\n", plain).strip()


def cut_signature(text: str):
    """
    Drop everything after the last sign-off line, including the rest of that line.

    Args:
        text: plain comment text

    Returns:
        (text, cut) where cut is True when a signature block was removed
    """
    last = None
    for match in _SIGN_OFF_PATTERN.finditer(text):
        last = match
    if last is None:
        return text, False
    # Keep the closing word itself and nothing after it
    closing = re.match(r"[ \t]*([A-Za-z]+(?:\s+[A-Za-z]+)*)", last.group(0))
    kept = text[: last.start()] + (closing.group(1) if closing else "")
    return kept.rstrip(), True


def replace_contacts(text: str, names: list):
    """
    Replace email addresses, phone numbers, street addresses and the given name strings with tokens.

    Args:
        text: plain text
        names: strings to replace with [name], longest first, as name_parts() returns them

    Returns:
        (text, count) where count is the number of replacements made
    """
    count = 0
    for pattern, token in (
        (_EMAIL_PATTERN, EMAIL_TOKEN),
        (_STREET_ADDRESS_PATTERN, ADDRESS_TOKEN),
        (_PO_BOX_PATTERN, ADDRESS_TOKEN),
        (_STATE_ZIP_PATTERN, ADDRESS_TOKEN),
        (_PHONE_PATTERN, PHONE_TOKEN),
    ):
        text, replaced = pattern.subn(token, text)
        count += replaced
    for name in names:
        text, replaced = re.subn(rf"(?<!\w){re.escape(name)}(?!\w)", NAME_TOKEN, text, flags=re.I)
        count += replaced
    return text, count


def redact_comment_text(raw, submitter_name=None) -> dict:
    """
    Produce the comment text that is written: HTML stripped, signature dropped, contacts and the submitter's name
    replaced.

    Args:
        raw: the comment field as the API returns it, or None
        submitter_name: the name parse_title() found in the title, or None

    Returns:
        A dictionary with comment_text (None when there is no text), signature_removed and redaction_count
    """
    if not isinstance(raw, str) or not raw.strip():
        return {"comment_text": None, "signature_removed": False, "redaction_count": 0}
    text = strip_html(raw)
    text, cut = cut_signature(text)
    text, count = replace_contacts(text, name_parts(submitter_name))
    return {
        "comment_text": text or None,
        "signature_removed": cut,
        "redaction_count": count,
    }


def redact_free_text(raw, submitter_name=None):
    """
    Redact a short field such as an attachment title: contacts and the submitter's name replaced.

    Args:
        raw: the field as the API returns it, or None
        submitter_name: the name parse_title() found in the comment title, or None

    Returns:
        (text, count): the redacted text, or None for an empty value, and the number of replacements
    """
    if not isinstance(raw, str) or not raw.strip():
        return None, 0
    text = " ".join(strip_html(raw).split())
    return replace_contacts(text, name_parts(submitter_name))
