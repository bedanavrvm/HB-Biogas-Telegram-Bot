"""Keep FCA download proof out of application and Django request logs."""
import logging
import re


class DownloadProofFilter(logging.Filter):
    def filter(self, record):
        message = record.getMessage()
        if '/api/portal/fca-download/' in message:
            record.msg = re.sub(r'(/api/portal/fca-download/)[^/\s]+', r'\1[redacted]', message)
            record.args = ()
        return True
