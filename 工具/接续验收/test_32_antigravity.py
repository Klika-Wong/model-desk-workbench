import unittest


def classify(record):
    """A hook or a workbench lookup alone cannot establish client-side completion."""
    if record.get("surface") not in ("desktop", "cli"):
        return "unknown"
    if record.get("authorized") is not True or record.get("revoked") is not False:
        return "blocked"
    required = ("tool_discovered", "no_workspace", "invoked", "unique_match", "previous_verified")
    if any(record.get(k) is not True for k in required):
        return "unverified"
    if record.get("status") != "complete":
        return "unverified"
    for field in ("capture_authorized", "public_reply", "completion_receipt", "next_read", "deduplicated"):
        if record.get(field) is not True:
            return "read_only"
    return "synthetic_round_trip"


class AntigravityEvidence(unittest.TestCase):
    def test_separate_discovery_read_and_return(self):
        for surface in ("desktop", "cli"):
            read = dict(surface=surface, authorized=True, revoked=False, tool_discovered=True, no_workspace=True,
                        invoked=True, unique_match=True, previous_verified=True, status="complete")
            self.assertEqual(classify(read), "read_only")
            self.assertEqual(classify(dict(read, completion_receipt=True)), "read_only")
            full = dict(read, capture_authorized=True, public_reply=True,
                        completion_receipt=True, next_read=True, deduplicated=True)
            self.assertEqual(classify(full), "synthetic_round_trip")
            for field in ("capture_authorized", "public_reply", "completion_receipt", "next_read", "deduplicated"):
                self.assertEqual(classify(dict(full, **{field: "true"})), "read_only")
            for fields in [dict(tool_discovered=False), dict(invoked=False), dict(no_workspace=False),
                           dict(status="timeout"), dict(previous_verified=False)]:
                self.assertEqual(classify(dict(full, **fields)), "unverified")
            for fields in [dict(authorized=False), dict(revoked=True)]:
                self.assertEqual(classify(dict(full, **fields)), "blocked")
