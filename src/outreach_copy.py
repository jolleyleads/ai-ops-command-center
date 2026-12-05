"""Evidence-backed, reply-first outreach copy."""
import hashlib
import re

from src.company_identity import owned_host

WEBSITE = 'https://automakeai.live'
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


def initial_email(lead, evidence, quote=''):
    company = plain(lead.company) or 'your business'
    recipient = plain(lead.contact_name).split(' ')[0] if lead.contact_name else f'{company} team'
    quote = ' '.join(str(quote or '').split())
    sources = primary_copy_sources(lead, evidence)
    # Only cite a fact when the excerpt actually appears in an owned source.
    supported = 12 <= len(quote) <= 180 and not re.search(r'https?://|@|[“”\r\n]', quote)
    supported = supported and any(quote in ' '.join(str(row.get('page_text') or row.get('text') or '').split())
                                  for row in sources)
    research = f'I saw this on your website: “{quote}”.' if supported else ''
    if getattr(lead, 'verification', '') == 'USER_PROVIDED':
        company = 'your business'
        recipient = plain(lead.contact_name).split(' ')[0] if lead.contact_name else 'there'
        research = ''
        supported = False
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
    paragraphs = [f'Hey {recipient},', question]
    if research:
        paragraphs.append(research)
    paragraphs.extend([
        'I help businesses follow up on missed inquiries and open estimates, and book appointments automatically.',
        'Would you like to see a quick example for your business?',
        SIGNATURE,
        'If this is not relevant, reply unsubscribe and I will stop reaching out.',
    ])
    body = '\n\n'.join(paragraphs)
    return {'subject': subject, 'body': body,
            'template': f'reply_first_v3_{variant}', 'compliment_source_backed': bool(supported)}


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
    return subject == expected['subject'] and body == expected['body']


def approved_initial(lead, evidence):
    """One source of truth for unsent previews and the first send."""
    subject, body = getattr(lead, 'subject', ''), getattr(lead, 'body', '')
    if matches_initial_email(lead, evidence, subject, body):
        return {'subject': subject, 'body': body}
    return initial_email(lead, evidence)
