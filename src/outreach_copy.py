"""Evidence-backed, reply-first outreach copy."""
import hashlib
import re

from src.company_identity import owned_host

WEBSITE = 'https://automakeai.live'
SHOWCASE_URL = 'https://automake-ai-showcase.onrender.com'
SHOWCASE_LINE = f'Watch a 91-second AutoMake AI walkthrough: {SHOWCASE_URL}'
SIGNATURE = f'Matt Jolley\nFounder | AutoMake AI\n{WEBSITE}\n757 840 9648'


def plain(value, limit=300):
    return re.sub(r'[\u2010-\u2015-]+', ' ', ' '.join(str(value or '').split()))[:limit]


def primary_copy_sources(lead, evidence):
    rows = evidence if isinstance(evidence, list) else [evidence]
    rows = rows + [source for row in rows if isinstance(row, dict)
                   for source in row.get('outreach_copy_sources') or []]
    return [row for row in rows if isinstance(row, dict)
            and row.get('directly_fetched') is True and row.get('http_status') == 200
            and owned_host(row.get('url', ''), lead.source_url or '')]


# A narrower verified service makes the email more useful than a generic
# industry opener. Rules produce our wording; site text never supplies it.
_SERVICES = (
    (r"geothermal(?: heat pump)?(?: systems?| installation| services?)?", "geothermal systems", "geothermal estimates"),
    (r"(?:ev|electric vehicle) charg(?:ers?|ing stations?)(?: installation| installs?)?", "EV chargers", "EV charger estimates"),
    (r"(?:electrical |service )?panel upgrades?", "panel upgrades", "panel-upgrade estimates"),
    (r"(?:ductless )?mini[ -]splits?", "ductless mini-splits", "mini-split estimates"),
    (r"commercial refrigeration", "commercial refrigeration", "commercial refrigeration quotes"),
    (r"heat pumps?", "heat pumps", "heat pump estimates"),
    (r"duct cleaning", "duct cleaning", "duct-cleaning estimates"),
    (r"(?:roof replacements?|roof repairs?)", "roofing", "roofing estimates"),
    (r"drain cleaning", "drain cleaning", "drain-cleaning quotes"),
    (r"(?:hvac |heating and cooling )?(?:maintenance (?:plans|agreements)|service agreements)", "maintenance plans", "maintenance-plan quotes"),
)
_SERVICE_VERB = (r"\b(?:we\s+(?:also\s+)?|our team\s+(?:also\s+)?|"
                 r"our (?:technicians|contractors)\s+)"
                 r"(?:install(?: and service)?|service|offer|provide|handle|specialize in)\s+"
                 r"(?:(?:residential|commercial|high[ -]efficiency|new|professional)\s+){0,3}")
_NEGATION = re.compile(r"\b(?:not|never|no longer|discontinued|do not|don['’]t|"
                       r"aren['’]t|cannot|can['’]t|no)\b", re.I)


def researched_service(sources):
    texts = [' '.join(str(row.get('page_text') or row.get('text') or '').split())[:30000]
             for row in sources[:12]]
    for pattern, service, estimates in _SERVICES:
        positive = re.compile(_SERVICE_VERB + r"(?:" + pattern + r")\b", re.I)
        contradictory = re.compile(
            r"\b(?:no longer|do not|don['’]t|cannot|can['’]t|not offering|not available)"
            r"[^.!?;]{0,85}\b(?:" + pattern + r")\b", re.I)
        if any(contradictory.search(text) for text in texts):
            continue
        if any(positive.search(text) for text in texts):
            return service, estimates
    return '', ''


def initial_email(lead, evidence, quote=''):
    company = plain(lead.company) or 'your business'
    recipient = plain(lead.contact_name).split(' ')[0] if lead.contact_name else f'{company} team'
    quote = ' '.join(str(quote or '').split())
    sources = primary_copy_sources(lead, evidence)
    # Only cite a fact when the excerpt actually appears in an owned source.
    supported = 12 <= len(quote) <= 180 and not re.search(r'https?://|@|[“”\r\n]', quote)
    supported = supported and any(quote in ' '.join(str(row.get('page_text') or row.get('text') or '').split())
                                  for row in sources)
    service, estimates = researched_service(sources)
    if _NEGATION.search(quote):
        supported = False
    research = (f'I saw on your site that you handle {service}.' if service else
                f'I saw this on your website: “{quote}”.' if supported else '')
    if getattr(lead, 'verification', '') == 'USER_PROVIDED':
        company = 'your business'
        recipient = plain(lead.contact_name).split(' ')[0] if lead.contact_name else 'there'
        research = ''
        supported = False
        estimates = ''
    context = f'{company} {quote if supported else ""}'.lower()
    if re.search(r'\bhvac\b|heating|cooling|air conditioning', context):
        question = 'What happens when a customer calls while your crew is on a service job?'
    elif re.search(r'electric|electrical', context):
        question = 'Who follows up on estimates when your crew is out on a job?'
    elif re.search(r'roof', context):
        question = 'Who follows up with homeowners who have not answered their estimate?'
    elif re.search(r'contract|construction|plumb', context):
        question = 'When you are on a jobsite, who handles your next customer inquiry?'
    else:
        question = 'What happens to new inquiries when your team is busy with customers?'
    # Stable assignment by company prevents changing a preview on refresh.
    assignment = company if company != 'your business' else getattr(lead, 'contact_email', '') or recipient
    variant = hashlib.sha256(assignment.casefold().encode()).digest()[0] % 2
    topic = 'missed inquiries?' if variant == 0 else 'open estimates?'
    subject = f'{recipient}, {topic}' if lead.contact_name else topic.capitalize()
    paragraphs = [f'Hey {recipient},']
    if research:
        paragraphs.append(research)
        work = estimates or 'new inquiries and open estimates'
        paragraphs.append(f'I put together an idea to follow up on {work} and book appointments. I’d handle the setup and follow-ups, so it doesn’t add another task to your day.')
    else:
        paragraphs.extend([question,
            'I can set up and run your inquiry and estimate follow-ups, and book appointments, so it doesn’t add another task to your day.'])
    paragraphs.extend([
        'Would you like to see a quick example?',
        SHOWCASE_LINE,
        SIGNATURE,
        'If this is not relevant, reply unsubscribe and I will stop reaching out.',
    ])
    body = '\n\n'.join(paragraphs)
    return {'subject': subject, 'body': body,
            'template': f'reply_first_v4_{variant}', 'compliment_source_backed': bool(research)}


def followup_email(lead, number):
    subject = getattr(lead, 'subject', '') or 'Missed inquiries?'
    recipient = plain(lead.contact_name).split(' ')[0] if lead.contact_name else 'there'
    if number == 1:
        message = ('One other thought: old estimates can turn into booked work with timely follow-up. '
                   'I can show you how to keep that follow-up running without adding another task to your day.\n\n'
                   'Would seeing an example be useful?')
    else:
        message = ('Last note from me. If keeping up with customer inquiries or estimates is a priority, '
                   'I would be happy to share a simple workflow.\n\nIs that something worth exploring?')
    return {'subject': subject, 'body': f'Hey {recipient},\n\n{message}\n\n{SIGNATURE}\n\nIf not, reply unsubscribe and I will stop reaching out.'}


def subject_variant(subject):
    """Group actual persisted subjects (also preserved by follow-ups)."""
    subject = str(subject or '').casefold().strip()
    for suffix, variant in [('missed inquiries?', 'Missed inquiries'), ('open estimates?', 'Open estimates')]:
        if subject == suffix or subject.endswith(', ' + suffix):
            return variant
    return None


def matches_initial_email(lead, evidence, subject, body):
    """Recognize the approved template, allowing its source-backed compliment."""
    quote = ''
    match = re.search(r'^I saw this on your website: “(.+)”\.$', str(body or ''), re.M)
    if match:
        quote = match.group(1)
    expected = initial_email(lead, evidence, quote)
    # Previously reviewed introductions remain valid without changing queued copy.
    legacy_body = expected['body'].replace(SHOWCASE_LINE + '\n\n', '', 1)
    return subject == expected['subject'] and body in (expected['body'], legacy_body)


def approved_initial(lead, evidence):
    """One source of truth for unsent previews and the first send."""
    subject, body = getattr(lead, 'subject', ''), getattr(lead, 'body', '')
    if matches_initial_email(lead, evidence, subject, body):
        return {'subject': subject, 'body': body}
    return initial_email(lead, evidence)
