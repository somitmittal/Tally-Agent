import os, unittest
for k in list(os.environ):
    if k.startswith(('RAZORPAY','STRIPE','WHATSAPP','SMTP','PAYMENTS')): del os.environ[k]
from platform import payments, capture
from platform.mailer import Mailer
class GapSlots(unittest.TestCase):
    def test_payments_not_live_without_keys(self):
        self.assertFalse(payments.status()['payments_live'])
    def test_bad_signatures_rejected(self):
        with self.assertRaises(Exception): payments.parse_webhook('razorpay', b'{}', 'bad')
        with self.assertRaises(Exception): capture.parse_whatsapp_webhook(b'{}', 'sha256=bad')
    def test_mailer_honest_no_smtp(self):
        r=Mailer(mode='none').send('a@b.in','Hi','body')
        self.assertFalse(r['email_sent'])
    def test_capture_status_honest(self):
        self.assertFalse(capture.status()['whatsapp']['routed'])
if __name__=='__main__': unittest.main()
