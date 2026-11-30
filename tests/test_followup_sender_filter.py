from src.followup_control import classify_inbound, prospect_reply_state, followup_permission
from src.gmail_reply_parser import message_to_evidence


def test_sent_alias_is_not_a_customer_reply():
    outbound = message_to_evidence({'id': 'sent', 'labelIds': ['SENT'], 'payload': {
        'headers': [{'name': 'From', 'value': 'Matt <alias@example.com>'}]}})
    outbound['text'] = 'Would a quick call be useful?'
    state = classify_inbound([outbound], sender_email='sales@example.com')
    assert not state['replied'] and not state['stop']


def test_unrecognized_inbound_cannot_trigger_reply_or_followup():
    state = classify_inbound([{'id': 'bounce', 'from_email': 'other@example.com',
                              'text': 'What is the cost?'}], sender_email='sales@example.com')
    scoped = prospect_reply_state(state, 'owner@example.com')
    assert not scoped['replied'] and scoped['stop']
    assert not followup_permission(reply_state=scoped, follow_up_count=0, max_followups=2,
                                  thread_id='thread', contact_email='owner@example.com')['allowed']


def test_real_prospect_reply_survives_sender_filter_and_keeps_latest():
    state = classify_inbound([
        {'id': '1', 'from_email': 'owner@example.com', 'text': 'Interested', 'internal_date': '100'},
        {'id': '2', 'from_email': 'owner@example.com', 'text': 'Tomorrow at 3', 'internal_date': '200'},
        {'id': '3', 'from_email': 'alias@example.com', 'text': 'What are your needs?', 'label_ids': ['SENT']},
    ], sender_email='sales@example.com')
    scoped = prospect_reply_state(state, 'owner@example.com')
    assert scoped['replied'] and scoped['reply_evidence'][-1]['message_id'] == '2'


def test_optout_wins_over_later_reply():
    state = classify_inbound([
        {'id': '1', 'from_email': 'owner@example.com', 'text': 'Please unsubscribe me', 'internal_date': '100'},
        {'id': '2', 'from_email': 'owner@example.com', 'text': 'Thanks', 'internal_date': '200'},
    ], sender_email='sales@example.com')
    scoped = prospect_reply_state(state, 'owner@example.com')
    assert scoped['opted_out'] and scoped['reply_evidence'][-1]['message_id'] == '1'
