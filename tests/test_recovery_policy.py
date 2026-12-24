import unittest
from datetime import datetime,timedelta
from src.recovery_policy import provider_request, quota_rejected, retry_delay, claim_decision, recovery_summary


class Response:
    def __init__(self, code, reason=None, headers=None):
        self.status_code=code
        self.reason=reason
        self.headers=headers or {}
    def json(self):
        return {"error":{"errors":[{"reason":self.reason}]}}


class RecoveryPolicyTests(unittest.TestCase):
    def invoke(self,responses,write=False):
        calls=[];sleeps=[]
        def call():
            calls.append(1)
            item=responses.pop(0)
            if isinstance(item,Exception):raise item
            return item
        r=provider_request(call,write=write,pace=lambda:None,pause=sleeps.append)
        return r,calls,sleeps

    def test_quota_backoff_then_success(self):
        r,calls,sleeps=self.invoke([Response(403,"rateLimitExceeded"),Response(429),Response(200)])
        self.assertEqual(r.status_code,200)
        self.assertEqual(len(calls),3)
        self.assertGreater(sleeps[1],sleeps[0])
    def test_ordinary_403_does_not_retry(self):
        r,calls,_=self.invoke([Response(403,"forbidden")])
        self.assertEqual(len(calls),1)
        self.assertFalse(quota_rejected(r))
    def test_read_retries_gateway(self):
        r,calls,_=self.invoke([Response(502),Response(200)])
        self.assertEqual(len(calls),2)
        self.assertEqual(r.status_code,200)
    def test_ambiguous_send_never_replays(self):
        r,calls,_=self.invoke([Response(502)],write=True)
        self.assertEqual(r.status_code,502)
        self.assertEqual(len(calls),1)
        with self.assertRaises(TimeoutError):self.invoke([TimeoutError()],write=True)
    def test_explicit_quota_rejection_can_retry(self):
        r,calls,_=self.invoke([Response(403,"userRateLimitExceeded"),Response(200)],write=True)
        self.assertEqual(r.status_code,200)
        self.assertEqual(len(calls),2)
    def test_long_retry_after_not_ignored(self):
        r,calls,_=self.invoke([Response(429,headers={"Retry-After":"120"})])
        self.assertEqual(len(calls),1)
        self.assertEqual(r.status_code,429)
        self.assertIsNone(retry_delay(0,"120"))
    def test_success_is_never_reclaimed(self):
        now=datetime.utcnow()
        self.assertEqual(claim_decision("succeeded",now,now,"{}",now)[0],"succeeded")
    def test_failed_window_cooldown_then_retry(self):
        now=datetime.utcnow()
        self.assertEqual(claim_decision("failed",now,now,'{"attempt":1}',now)[0],"cooldown")
        self.assertEqual(claim_decision("failed",now,now,'{"attempt":1}',now+timedelta(minutes=2))[:2],("retry",2))
    def test_active_run_not_reclaimed(self):
        now=datetime.utcnow()
        self.assertEqual(claim_decision("running",now,None,'{"attempt":1}',now+timedelta(minutes=5))[0],"running")
    def test_stale_run_and_retry_budget(self):
        now=datetime.utcnow()
        self.assertEqual(claim_decision("running",now,None,'{"attempt":1}',now+timedelta(minutes=50))[:2],("retry",2))
        self.assertEqual(claim_decision("failed",now,now,'{"attempt":4}',now+timedelta(minutes=30))[0],"exhausted")
    def test_unsafe_work_stays_paused(self):
        self.assertEqual(recovery_summary({"ok":False,"error":"INBOUND_SCAN_FAILED"})["action"],"pause_sends_until_inbox_recovers")

if __name__=="__main__": unittest.main()
