"""Forge one stored quote after publication, to prove the report page refuses it.

`python -m tests.evaluation.browser_tamper <reportId>`. Test database only.
"""

import sys

from pymongo import MongoClient

from app.config import TEST_DB, validate_test_target
from tests.conftest import TEST_URI

validate_test_target(TEST_URI)
client = MongoClient(TEST_URI)
reports = client[TEST_DB].reports
report = reports.find_one({"_id": sys.argv[1]})
evidence = report["ratings"][0]["claims"][0]["evidence"][0]
# Same length, so the range is still well formed: only the words are wrong.
evidence["quote"] = "X" * len(evidence["quote"])
reports.replace_one({"_id": report["_id"]}, report)
client.close()
