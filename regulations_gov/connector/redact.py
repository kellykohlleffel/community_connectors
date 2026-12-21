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
# A submitter field can name a person and an organization together ("Name, Title, Organization", "Name on behalf
# of Organization" or "Organization signed by Name"). Each part is judged on its own, so the person's part is
# dropped and the organization's kept.
_NAME_PART_SEPARATORS = re.compile(r"\s*(?:[,;/|]|\s-\s|\s+on behalf of\s+)\s*", re.IGNORECASE)
# "By" and "from" also occur inside organizations' names ("Voices from the Valley Coalition"), so a part is split
# there only between an organization and a person's name
_BY_OR_FROM = re.compile(r"\s+(?:[a-z]+ed\s+)?(?:by|from)\s+", re.IGNORECASE)

# Title shapes used by agencies on Regulations.gov
_ANONYMOUS_TITLE = re.compile(r"\banonymous\b", re.IGNORECASE)
_ANONYMOUS_NAME = re.compile(r"^(?:an?\s+)?anonymous\b", re.IGNORECASE)
_MASS_CAMPAIGN_TITLE = re.compile(
    r"^\s*mass\s+comment\s+campaign\b(?:\s+(?P<verb>\w+)\s+by\s+(?P<sponsor>.+?)|(?P<rest>.*?))"
    r"\s*(?P<count>\(\d[\d,]*\))?\s*\.?\s*$",
    re.IGNORECASE,
)
# Any title that names its author after "by" or "from" ("Comment submitted by ...", "Request for an extension from
# ..."). The text after the first such word is treated as the submitter's name, which errs toward removing text.
_SUBMITTED_BY_TITLE = re.compile(
    r"^\s*(?P<prefix>.*?\b(?:submitted\s+by|from|by|comments?\s+of|letter\s+of)\s+)"
    r"(?P<name>.+?)\s*\.?\s*$",
    re.IGNORECASE,
)
# A title that is only a person's name: two or three capitalized words, with an optional middle initial
_BARE_NAME_TITLE = re.compile(r"^[A-Z][\w'.-]+(?:\s+[A-Z]\.?)?(?:\s+[A-Z][\w'.-]+){1,2}$")
# A title in two parts around a dash or colon, such as "Letter to the agency - Name"
_TITLE_PART_SEPARATOR = re.compile(r"\s+[-:\u2013\u2014]\s+")
# A run of two or more capitalized words, which may be a person's name in a title of no known shape
_CAPITALIZED_RUN = re.compile(r"\b[A-Z][a-z'-]+(?:\s+(?:[A-Z]\.\s+)?[A-Z][a-z'-]+)+\b")
# Capitalized words that title documents rather than name people. A run of capitalized words is read as a name
# only after these are taken off its ends, and only when none of them is left inside it.
_TITLE_WORDS = frozenset(
    "Additional Appendix Attachment Attachments Comment Comments Data Docket Draft Exhibit Extension Federal "
    "Final Hearing Information Letter Letters Notice Part Petition Proposed Public Register Report Request "
    "Response Rule Section Statement Study Submission Summary Supplemental Supporting Table Testimony "
    "Transcript".split()
)
# After "letter of" or "comments of", a word that starts a subject rather than a name ("Letter of Support from
# ..."). The submitter is then everything after the first "from" or "by"; with no such word the title names no
# author, and the subject is still removed from the title in case it is a name.
_OF_SUBJECT_WORDS = frozenset(
    "support opposition concern concerns intent objection objections appeal interest inquiry".split()
)
_OF_PREFIX = re.compile(r"\b(?:comments?|letter)\s+of\s+$", re.IGNORECASE)
_FROM_OR_BY = re.compile(r"\s(?:from|by)\s+", re.IGNORECASE)
# A title that is a single word in capitals ("SMITH"), which may be a surname as well as an abbreviation
_CAPITALS_WORD_TITLE = re.compile(r"^[A-Z][A-Z'.-]+$")
# A submitter written as a lowercase description rather than a name ("a concerned citizen")
_DESCRIPTION_ARTICLES = ("a", "an")
# Short words that join or qualify a name rather than being one ("the public", "Jane and John Doe", "our family").
# They are never removed from the comment text on their own.
_FUNCTION_WORDS = frozenset(
    "about all and any are but for from her his its many may not our some than that the their them they this "
    "those was were with your".split()
)
# A person named with the organization they belong to ("Avery Example of the Example Water Board")
_PERSON_OF_ORGANIZATION = re.compile(
    r"^(?P<person>.+?)\s+of\s+(?P<organization>.+)$", re.IGNORECASE
)
# What a person's name looks like before "of": an optional honorific, then two to four capitalized words or
# initials ("Dr. Avery Q. Example")
_PERSON_NAME = re.compile(
    r"^(?:(?:Dr|Mr|Mrs|Ms|Mx|Prof|Rev|Hon)\.?\s+)?[A-Z][\w'.-]*(?:\s+[A-Z][\w'.-]*){1,3}$"
)
# A leading article, taken off an organization's name so "the Example Board" and "Example Board" group together
_LEADING_THE = re.compile(r"^the\s+", re.IGNORECASE)
_ORGANIZATION_UNKNOWN = re.compile(r"\b(?:unknown|not\s+identified)\b", re.IGNORECASE)

# Contact details in free text
_EMAIL_PATTERN = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# A North American phone number: optional +1, a three-digit area code with or without parentheses (or with only
# the closing one), then 3 and 4 digits, separated by spaces, dots or hyphens. It may touch letters or hyphens
# ("tel:", "cell-"), but not other digits. Bare ten-digit runs are included; FR document numbers such as
# 2023-05471 and docket and comment ids group their digits in fours and fives, so they do not match.
_PHONE_PATTERN = re.compile(
    r"(?<!\d)(?:\+?1[\s.-]?)?(?:\(?\d{3}\)[\s.-]?|\d{3}[\s.-]?)\d{3}[\s.-]?\d{4}(?!\d)"
)
_STREET_SUFFIXES = (
    "Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Way|Court|Ct|Place|Pl|Highway|Hwy|"
    "Parkway|Pkwy|Circle|Cir|Terrace|Ter|Trail|Trl"
)
_STREET_ADDRESS_PATTERN = re.compile(
    r"\b\d{1,6}\s+(?:[NSEW]\.?\s+)?(?:[A-Z0-9][\w'.-]*\s+){1,4}(?:" + _STREET_SUFFIXES + r")\b\.?"
    r"(?:,?\s*(?:Suite|Ste|Apt|Unit|#)\.?\s*[\w-]+)?"
)
# The same in lowercase, for the full street words only and with no ordinary words between the number and the
# street word, so "12 miles down the county road" is not an address
_LOWERCASE_STREET_ADDRESS_PATTERN = re.compile(
    r"\b\d{1,6}\s+(?:[nsew]\.?\s+)?"
    r"(?:(?!(?:the|a|an|of|to|in|on|at|by|for|and|or|down|up|from|miles?|feet|foot|ft|minutes?|hours?|"
    r"blocks?|percent|lane)\b)[a-z][a-z'.-]*\s+){1,3}"
    r"(?:street|avenue|road|boulevard|court|highway|parkway|circle|terrace|trail)\b",
    re.IGNORECASE,
)
_PO_BOX_PATTERN = re.compile(r"\bP\.?\s?O\.?\s+Box\s+\d+\b", re.IGNORECASE)
# A two-letter state code followed by a ZIP code, as on the last line of a mailing address
_STATE_ZIP_PATTERN = re.compile(r"\b[A-Z]{2}\s+\d{5}(?:-\d{4})?\b")

# A sign-off line. Everything after the last one is a signature block and is dropped. The formal closings may
# carry a short name on the same line ("Sincerely, Name" or "Sincerely Name"); "Thank you" and "Thanks" count only
# when they stand alone on their line, because they also open ordinary sentences. A closing word that opens a
# paragraph ("Respectfully, I disagree ...") is not a sign-off.
_SIGN_OFF_PATTERN = re.compile(
    r"^[ \t]*(?:(?P<closing>sincerely(?:\s+yours)?|respectfully(?:\s+submitted|\s+yours)?|best\s+regards|"
    r"kind\s+regards|warm\s+regards|regards|cordially|yours\s+sincerely|yours\s+truly|"
    r"very\s+truly\s+yours|best\s+wishes)\b(?P<rest>[^\n]*)"
    r"|(?P<casual>thank\s+you|thanks|best)[ \t]*[,.!]?[ \t]*)$",
    re.IGNORECASE | re.MULTILINE,
)
# The most words a name may take after a closing on its line, and the most characters a signature block below a
# sign-off may hold. A longer remainder is the comment going on, not a signature.
_MAX_SIGN_OFF_NAME_WORDS = 10
_MAX_SIGNATURE_CHARACTERS = 500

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
        True when the name contains an organization marker as a whole word. An all-capital word alone, such as an
        abbreviation, is not enough: a surname written in capitals has the same shape.
    """
    name = (name or "").strip(" .")
    return bool(_ORGANIZATION_PATTERN.search(name))


def split_name(name: str, people=()) -> list:
    """
    Split a submitter name into the parts judged one by one: around commas, slashes, " - ", "on behalf of" and a
    "by" or "from" ("Example Board signed by Avery Example"), and a person's name from the organization after "of"
    ("Avery Example of the Example Water Board") when the part before "of" looks like a person's name or is the
    commenter the API's name fields give. An organization named "of" another organization whose name looks like a
    person's ("Example Unlimited of Example County") is split too and loses its own name, which errs toward
    removing text; "Trout Unlimited of the Example Chapter" stays whole, because "Example Chapter" is not an
    organization's name.

    Args:
        name: a submitter name
        people: the commenter's names from the API's first and last name fields

    Returns:
        The non-empty parts
    """
    known = {" ".join(person.split()).casefold() for person in people if isinstance(person, str)}
    parts = []
    for listed in _NAME_PART_SEPARATORS.split(name or ""):
        for part in split_by_or_from(listed.strip(" ."), known):
            part = part.strip(" .")
            of = _PERSON_OF_ORGANIZATION.match(part)
            if of and is_person_name(of.group("person"), known):
                if is_organization(of.group("organization")):
                    parts.extend((of.group("person"), of.group("organization")))
                    continue
            if part:
                parts.append(part)
    return parts


def is_person_name(text: str, known=frozenset()) -> bool:
    """
    Decide whether text looks like a person's name: two to four capitalized words or initials, with an optional
    honorific, none of them a document word, or one of the commenter's names from the API's name fields. An
    organization's name never counts.

    Args:
        text: part of a submitter name
        known: the commenter's names, each casefolded with its spaces normalized

    Returns:
        True when the text is read as a person's name
    """
    looks_like_person = bool(_PERSON_NAME.match(text)) and not any(
        word in _TITLE_WORDS for word in text.split()
    )
    is_known = " ".join(text.split()).casefold() in known
    return (looks_like_person or is_known) and not is_organization(text)


def split_by_or_from(part: str, known=frozenset()) -> list:
    """
    Split a part of a submitter name at "by" or "from" after an organization's name, when what follows is not an
    organization's ("Example Board signed by Smith"), or before one, when what comes first looks like a person's
    name ("Avery Example from the Example Board"). Any other "by" or "from" is part of the name, so "Voices from
    the Valley Coalition" stays whole.

    Args:
        part: one part of a submitter name
        known: the commenter's names, each casefolded with its spaces normalized

    Returns:
        The two sides, or the part alone
    """
    for match in _BY_OR_FROM.finditer(part):
        before, after = part[: match.start()].strip(" ."), part[match.end() :].strip(" .")
        if is_organization(before) and after and not is_organization(after):
            return [before, after]
        if is_organization(after) and is_person_name(before, known):
            return [before, after]
    return [part]


def people_in_field(name: str, people=()) -> list:
    """
    The parts of a submitter field, such as the detail's organization field, that look like a person's name, so
    a job title ("President") or a placeholder ("N/A") in the field is not removed from the comment text.

    Args:
        name: such as "Avery Example of the Example Water Board" or "Avery Example"
        people: the commenter's names from the API's first and last name fields

    Returns:
        The person-shaped parts
    """
    known = {" ".join(person.split()).casefold() for person in people if isinstance(person, str)}
    return [part for part in split_name(name, people) if is_person_name(part, known)]


def organization_part(name: str, people=()):
    """
    Keep the organization from a submitter name and drop any person named with it.

    Args:
        name: such as "Example Water Utility" or "A Person, Director, Example Water Utility"
        people: the commenter's names from the API's first and last name fields

    Returns:
        The parts that are organizations, each without a leading "the", joined with "; ", or None when no part is
        one
    """
    kept = [
        _LEADING_THE.sub("", part) for part in split_name(name, people) if is_organization(part)
    ]
    return "; ".join(kept) if kept else None


def person_part(name: str, people=()):
    """
    The parts of a submitter name that are not an organization's, which are removed from the comment text.

    Args:
        name: such as "A Person, Director, Example Water Utility"
        people: the commenter's names from the API's first and last name fields

    Returns:
        Those parts joined with a space, or None when every part is an organization's
    """
    dropped = [part for part in split_name(name, people) if not is_organization(part)]
    return " ".join(dropped) if dropped else None


def name_parts(names) -> list:
    """
    List the names to remove from a comment, without blanks or repeats.

    Args:
        names: one name or a list of names (from the title and the detail's name fields); None entries are skipped

    Returns:
        Each name with its spaces normalized, longest first
    """
    if isinstance(names, str) or names is None:
        names = [names]
    found = {" ".join(name.split()) for name in names if isinstance(name, str) and name.strip()}
    return sorted(found, key=len, reverse=True)


def name_patterns(names: list) -> list:
    """
    Build the patterns that find a submitter's name in text.

    A name of two or more words is found in any case, with its words joined by spaces or underscores. A one-word
    name ("Ng", "jdoe", "Will", "SMITH") is found only as written, capitalized and in capitals, so "Will" removes
    "Will" and "WILL" but not "will", and "SMITH" removes "Smith"; it is never matched below two letters or when
    it is a document word, a subject word, or a short joining word written in lowercase. A single word of a
    longer name is found as written (unless all lowercase),
    capitalized and in capitals, so a submitter named "Will Price" does not remove "will" or "price" from the
    comment, one named "JANE DOE" has "Jane" removed too, and one entered as "jane doe" still has "Jane" and "DOE"
    removed. Document words such as "Proposed" or "Rule", subject words such as "Support", and short joining words
    such as "the" or "and" are never removed on their own.

    Args:
        names: full names, as name_parts() returns them

    Returns:
        Compiled patterns, full names first, then single words longest first
    """
    full_patterns = []
    words = set()
    for name in names:
        parts = [part.strip(".,()") for part in re.split(r"[\s,]+", name)]
        parts = [part for part in parts if part]
        if not parts:
            continue
        if len(parts) == 1:
            word = parts[0]
            joining = word.islower() and word in _FUNCTION_WORDS
            subject = word.title() in _TITLE_WORDS or word.lower() in _OF_SUBJECT_WORDS
            if len(word) >= 2 and word[:1].isalpha() and not (joining or subject):
                words.update(
                    {word, word[:1].upper() + word[1:], word[:1].upper() + word[1:].lower()}
                )
                words.add(word.upper())
            continue
        joined = r"[\s_]+".join(re.escape(part) for part in parts)
        # A sentence's closing period after the name is kept
        full_patterns.append(
            re.compile(rf"(?<![A-Za-z0-9]){joined}(?![A-Za-z0-9])", re.IGNORECASE)
        )
        for part in parts:
            too_short = len(part) < _MIN_NAME_PART_LENGTH or not part[:1].isalpha()
            if too_short or is_ordinary_word(part):
                continue
            words.update({part.upper(), part[:1].upper() + part[1:].lower()})
            if not part.islower():
                words.update({part, part[:1].upper() + part[1:]})
    word_patterns = [
        re.compile(rf"(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])")
        for word in sorted(words, key=len, reverse=True)
    ]
    return full_patterns + word_patterns


def is_ordinary_word(word: str) -> bool:
    """
    Decide whether a word of a submitter name is never removed from the text on its own.

    Args:
        word: one word of a name

    Returns:
        True for a document word ("Proposed"), a subject word ("Support") or a short joining word ("the")
    """
    lowered = word.lower()
    return (
        word.title() in _TITLE_WORDS or lowered in _OF_SUBJECT_WORDS or lowered in _FUNCTION_WORDS
    )


def trim_title_words(words: list) -> list:
    """
    Take the document words off both ends of a run of capitalized words.

    Args:
        words: the words of the run

    Returns:
        The words left between them
    """
    start, end = 0, len(words)
    while start < end and words[start] in _TITLE_WORDS:
        start += 1
    while end > start and words[end - 1] in _TITLE_WORDS:
        end -= 1
    return words[start:end]


def is_title_word_run(words: list) -> bool:
    """
    Decide whether capitalized words are document wording rather than a person's name.

    Args:
        words: the words of a capitalized run

    Returns:
        True when fewer than two words remain after the title words are taken off both ends, or when a title word
        is left inside
    """
    trimmed = trim_title_words(words)
    return len(trimmed) < 2 or any(word in _TITLE_WORDS for word in trimmed)


def is_bare_name(text: str) -> bool:
    """
    Decide whether text is only a person's name: two or three capitalized words, not all of them document words.

    Args:
        text: a title or a part of one

    Returns:
        True for text such as "Avery Q. Example"
    """
    return bool(_BARE_NAME_TITLE.match(text)) and not is_title_word_run(text.split())


def name_in_run(run: str):
    """
    Read the possible person's name in a run of capitalized words.

    Args:
        run: such as "Avery Example Comment Letter"

    Returns:
        The run without the title words at its ends ("Avery Example"), or None when it is document wording
    """
    words = run.split()
    if is_title_word_run(words) or is_organization(run):
        return None
    return " ".join(trim_title_words(words))


def parse_title(title, people=()):
    """
    Turn a comment title into a submitter type, the organization's name when there is one, a title without the
    submitter's name, and the name itself, which is used only to remove it from the comment text and never stored.

    Args:
        title: the comment title as the API returns it, or None
        people: the commenter's names from the API's first and last name fields, which tell a person named "of"
            an organization from an organization's own name

    Returns:
        A dictionary with submitter_type, submitter_organization, title and submitter_name
    """
    text = " ".join(title.split()) if isinstance(title, str) else ""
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
        organization = organization_part(sponsor, people)
        verb = campaign.group("verb").lower()
        result["submitter_organization"] = organization
        result["title"] = (
            f"Mass Comment Campaign {verb} by {organization or NAME_TOKEN} {count}".strip()
        )
        result["submitter_name"] = person_part(sponsor, people)
        return result

    submitted = _SUBMITTED_BY_TITLE.match(text)
    names_anonymous = submitted is None or _ANONYMOUS_NAME.match(submitted.group("name"))
    if submitted is not None and _ANONYMOUS_TITLE.search(submitted.group("prefix")):
        # "Anonymous comment from the public" names no one, but "Anonymous Comment from Jane Doe" names a person
        names_anonymous = names_anonymous or not names_a_person(
            submitted.group("name"), submitted.group("prefix"), people
        )
    if _ANONYMOUS_TITLE.search(text) and names_anonymous:
        # "Anonymous public comment" or "Comment submitted by Anonymous"; a name followed by the word
        # ("... by Avery Example (anonymous tip line)") is still a name
        result["submitter_type"] = SUBMITTER_ANONYMOUS
        return result
    if submitted:
        name, prefix = submitted.group("name"), submitted.group("prefix")
        if _OF_PREFIX.search(prefix):
            name, prefix, subject_only = split_of_subject(name, prefix)
            if subject_only:
                return parse_subject_title(name, prefix, people, result)
        described = name.islower() and name.split()[0] in _DESCRIPTION_ARTICLES
        if described and len(split_name(name)) == 1:
            # "Comment submitted by a concerned citizen" describes the submitter without naming anyone
            return result
    elif is_organization(text) or is_bare_name(text):
        name, prefix = text, ""
    else:
        return parse_other_title(text, result)
    organization = organization_part(name, people)
    if organization is not None:
        result["submitter_type"] = SUBMITTER_ORGANIZATION
        result["submitter_organization"] = organization
        result["title"] = f"{prefix}{organization}"
        # A person named beside the organization is removed from the text too
        result["submitter_name"] = person_part(name, people)
        return result
    result["submitter_type"] = SUBMITTER_INDIVIDUAL
    result["title"] = f"{prefix}{NAME_TOKEN}"
    result["submitter_name"] = name
    return result


def parse_subject_title(name: str, prefix: str, people, result: dict) -> dict:
    """
    Read a title that opens with a subject and names no author after "from" or "by" ("Letter of Support",
    "Letter of Support - Example Water Board"). The subject word stays in the title; an organization after it is
    kept, capitalized text after it that is not only document words is read as a name and removed, and a subject
    that goes on in lowercase words loses only the names inside it.

    Args:
        name: the text after the prefix, starting with the subject word
        prefix: such as "Letter of "
        people: the commenter's names from the API's first and last name fields
        result: the parsed title so far, updated in place

    Returns:
        The parsed title
    """
    subject, _, rest = name.partition(" ")
    rest = rest.strip(" -:,;\u2013\u2014")
    if not rest:
        return result
    title = f"{prefix}{name}"
    if not rest[:1].isupper() and not _LEADING_THE.match(rest):
        # "Letter of Support for the Water Program": the subject goes on in words, and only a name inside it is
        # removed
        return parse_other_title(title, result)
    organization = organization_part(rest, people)
    if organization is not None:
        result["submitter_type"] = SUBMITTER_ORGANIZATION
        result["submitter_organization"] = organization
        result["title"] = f"{prefix}{subject} - {organization}"
        result["submitter_name"] = person_part(rest, people)
        return result
    words = rest.split()
    if is_title_word_run(words) and len(trim_title_words(words)) != 1:
        # "Letter of Support - Proposed Rule" is document wording
        return parse_other_title(title, result)
    result["title"] = title[: title.rindex(rest)] + NAME_TOKEN
    result["submitter_name"] = " ".join(trim_title_words(words))
    return result


def names_a_person(name: str, prefix: str, people=()) -> bool:
    """
    Decide whether the submitter part of a title whose opening says "anonymous" names a person, as in "Anonymous
    Comment from Jane Doe". A subject with no author ("Anonymous Letter of Support"), a description ("the public",
    "A Concerned Citizen") or one word ("Ohio") names no one.

    Args:
        name: the text after the title's "from", "by", "of" or dash
        prefix: the title's opening, up to and including that word
        people: the commenter's names from the detail's name fields

    Returns:
        True when the part is read as a person's name
    """
    if _OF_PREFIX.search(prefix):
        name, prefix, subject_only = split_of_subject(name, prefix)
        if subject_only:
            return False
    name = name.strip(" \"'()[]")
    if not name or name.split()[0].casefold() in _DESCRIPTION_ARTICLES:
        return False
    known = frozenset(" ".join(person.split()).casefold() for person in people if person)
    return is_person_name(name, known)


def split_of_subject(name: str, prefix: str):
    """
    Find the submitter in what follows "letter of" or "comments of".

    Args:
        name: the text after the prefix, such as "Support from Avery Example" or "the Example Association"
        prefix: such as "Letter of "

    Returns:
        (name, prefix, subject_only): when the text opens with a subject word and names someone after "from" or
        "by", everything after the first of them, with the subject moved into the prefix; when it opens with a
        subject word and names no one, the arguments unchanged and subject_only True; otherwise the arguments
        unchanged, so the whole text is read as the submitter
    """
    first_word = name.split()[0].strip(",:;").lower()
    if first_word not in _OF_SUBJECT_WORDS and first_word.title() not in _TITLE_WORDS:
        return name, prefix, False
    author = _FROM_OR_BY.search(name)
    if author is None:
        return name, prefix, True
    return name[author.end() :], prefix + name[: author.end()], False


def parse_other_title(text: str, result: dict) -> dict:
    """
    Read a title of no known shape. A part after a dash or colon that is only a person's name makes the comment an
    individual's; any other run of capitalized words that may be a name is replaced, so no title keeps a name.

    Args:
        text: the title with its spaces normalized
        result: the parse so far, of type other

    Returns:
        The parse, with the title redacted and the removed names in submitter_name
    """
    if _CAPITALS_WORD_TITLE.match(text) and text.strip(".").title() not in _TITLE_WORDS:
        # The title is removed in case it is a surname, but the word is left in the comment text, where an
        # abbreviation or topic ("PFAS", "EPA") is far more common
        result["title"] = NAME_TOKEN
        return result
    parts = _TITLE_PART_SEPARATOR.split(text)
    if len(parts) == 2:
        separator = _TITLE_PART_SEPARATOR.search(text).group(0)
        for index in (1, 0):
            part = parts[index].strip(" .")
            if is_bare_name(part) and not is_organization(part):
                parts[index] = NAME_TOKEN
                result["submitter_type"] = SUBMITTER_INDIVIDUAL
                result["title"] = separator.join(parts)
                result["submitter_name"] = part
                return result
    removed = []

    def replace_run(match):
        name = name_in_run(match.group(0))
        if name is None:
            return match.group(0)
        removed.append(name)
        return match.group(0).replace(name, NAME_TOKEN)

    result["title"] = _CAPITALIZED_RUN.sub(replace_run, text)
    if removed:
        result["submitter_name"] = removed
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
        if len(text) - match.end() > _MAX_SIGNATURE_CHARACTERS:
            continue
        rest = (match.group("rest") or "").strip(" \t,.:;!-")
        if len(rest.split()) > _MAX_SIGN_OFF_NAME_WORDS:
            continue
        last = match
    if last is None:
        return text, False
    # Keep the closing word itself and nothing after it
    closing = last.group("closing") or last.group("casual")
    kept = text[: last.start()] + " ".join(closing.split())
    return kept.rstrip(), True


def replace_contacts(text: str, names: list):
    """
    Replace email addresses, phone numbers, street addresses and the given names with tokens.

    Args:
        text: plain text
        names: full names to replace with [name], as name_parts() returns them

    Returns:
        (text, count) where count is the number of replacements made
    """
    count = 0
    for pattern, token in (
        (_EMAIL_PATTERN, EMAIL_TOKEN),
        (_STREET_ADDRESS_PATTERN, ADDRESS_TOKEN),
        (_LOWERCASE_STREET_ADDRESS_PATTERN, ADDRESS_TOKEN),
        (_PO_BOX_PATTERN, ADDRESS_TOKEN),
        (_STATE_ZIP_PATTERN, ADDRESS_TOKEN),
        (_PHONE_PATTERN, PHONE_TOKEN),
    ):
        text, replaced = pattern.subn(token, text)
        count += replaced
    for pattern in name_patterns(names):
        text, replaced = pattern.subn(NAME_TOKEN, text)
        count += replaced
    return text, count


def redact_comment_text(raw, submitter_name=None) -> dict:
    """
    Produce the comment text that is written: HTML stripped, signature dropped, contacts and the submitter's name
    replaced.

    Args:
        raw: the comment field as the API returns it, or None
        submitter_name: the name parse_title() found in the title, or a list of names, or None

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
        submitter_name: the name parse_title() found in the comment title, or a list of names, or None

    Returns:
        (text, count): the redacted text, or None for an empty value, and the number of replacements
    """
    if not isinstance(raw, str) or not raw.strip():
        return None, 0
    text = " ".join(strip_html(raw).split())
    return replace_contacts(text, name_parts(submitter_name))
