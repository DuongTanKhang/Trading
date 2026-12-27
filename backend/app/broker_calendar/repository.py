"""Atomic proposals and approvals, including the original source bytes."""
import hashlib
import json
from ..research_evidence import EvidenceStore
from .models import digest


def scope_id(account, server, symbol, fingerprint, slot):
    return digest([account, server, symbol, fingerprint, slot])


class CalendarRepository:
    def __init__(self, store=None):
        self.store = store or EvidenceStore()

    @staticmethod
    def schema(db):
        db.execute("CREATE TABLE IF NOT EXISTS calendar33_documents (hash TEXT PRIMARY KEY, body BLOB NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS calendar33_proposals (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS calendar33_heads (scope TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS calendar33_revisions
                   (scope TEXT, generation INTEGER, payload TEXT NOT NULL, PRIMARY KEY(scope,generation))""")

    def put_document(self, doc, body):
        if hashlib.sha256(body).hexdigest() != doc.sha256:
            raise ValueError("SOURCE_HASH_MISMATCH")
        with self.store.db() as db:
            self.schema(db)
            db.execute("INSERT OR IGNORE INTO calendar33_documents VALUES(?,?)", (doc.sha256, body))

    @staticmethod
    def audit(db, scope, head, method):
        db.execute("INSERT INTO calendar33_revisions VALUES(?,?,?)",
                   (scope, head["generation"], json.dumps({"proposal_id": head["approved_id"],
                    "approved_at_msc": head["approved_at_msc"], "method": method}, sort_keys=True)))

    def head(self, scope):
        with self.store.db() as db:
            self.schema(db)
            row = db.execute("SELECT payload FROM calendar33_heads WHERE scope=?", (scope,)).fetchone()
            return json.loads(row[0]) if row else None

    def proposal(self, pid):
        with self.store.db() as db:
            self.schema(db)
            row = db.execute("SELECT payload FROM calendar33_proposals WHERE id=?", (pid,)).fetchone()
            if not row:
                return None
            value = json.loads(row[0])
            return value if digest(value) == pid else None

    def document(self, sha):
        with self.store.db() as db:
            self.schema(db)
            row = db.execute("SELECT body FROM calendar33_documents WHERE hash=?", (sha,)).fetchone()
            return bytes(row[0]) if row and hashlib.sha256(row[0]).hexdigest() == sha else None

    def update(self, scope, status, proposal=None, documents=(), material=None):
        with self.store.db() as db:
            self.schema(db)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM calendar33_heads WHERE scope=?", (scope,)).fetchone()
            head = json.loads(row[0]) if row else {"generation": 0}
            for doc, body in documents:
                if hashlib.sha256(body).hexdigest() != doc.sha256:
                    raise ValueError("SOURCE_HASH_MISMATCH")
                db.execute("INSERT OR IGNORE INTO calendar33_documents VALUES(?,?)", (doc.sha256, body))
            if proposal:
                pid = digest(proposal)
                db.execute("INSERT OR IGNORE INTO calendar33_proposals VALUES(?,?)",
                           (pid, json.dumps(proposal, sort_keys=True)))
                head["proposal_id"] = pid
                # An approved scope may renew the same semantics with fresh source evidence.
                # A material change, lost clock, or revoked approval always needs review.
                if (head.get("approved_id") and not head.get("blocked") and
                        head.get("approved_material") == material):
                    prior = db.execute("SELECT payload FROM calendar33_proposals WHERE id=?",
                                       (head["approved_id"],)).fetchone()
                    old = json.loads(prior[0]) if prior else None
                    if (old and old["clock_binding"] == proposal["clock_binding"] and
                            min(d["retrieved_at_msc"] for d in proposal["sources"]) >
                            min(d["retrieved_at_msc"] for d in old["sources"])):
                        head.update(generation=head["generation"]+1, approved_id=pid,
                                    approved_at_msc=proposal["created_at_msc"])
                        self.audit(db, scope, head, "SAME_MATERIAL_RENEWAL")
            else:
                head.pop("proposal_id", None)
            # A failed fetch alone does not revoke unexpired approved evidence.
            if material is not None and head.get("approved_material") != material:
                head["blocked"] = True
            if status.get("invalidates"):
                head["blocked"] = True
            head["status"] = status
            db.execute("INSERT OR REPLACE INTO calendar33_heads VALUES(?,?)",
                       (scope, json.dumps(head, sort_keys=True)))
        return head

    def approve(self, scope, pid, identity, now):
        with self.store.db() as db:
            self.schema(db)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM calendar33_heads WHERE scope=?", (scope,)).fetchone()
            head = json.loads(row[0]) if row else {}
            row = db.execute("SELECT payload FROM calendar33_proposals WHERE id=?", (pid,)).fetchone()
            proposal = json.loads(row[0]) if row else None
            if (not proposal or digest(proposal) != pid or head.get("proposal_id") != pid or
                    head.get("status", {}).get("state") != "PROPOSAL_READY" or
                    proposal.get("identity") != identity or proposal.get("scope") != scope or
                    not 0 <= now-proposal["created_at_msc"] <= 600000):
                raise ValueError("CALENDAR_PROPOSAL_CHANGED")
            for doc in proposal["sources"]:
                raw = db.execute("SELECT body FROM calendar33_documents WHERE hash=?",
                                 (doc["sha256"],)).fetchone()
                if not raw or hashlib.sha256(raw[0]).hexdigest() != doc["sha256"]:
                    raise ValueError("CALENDAR_SOURCE_MISSING")
            head.update(generation=head.get("generation", 0)+1, approved_id=pid,
                        approved_material=proposal["material"], approved_at_msc=now, blocked=False)
            self.audit(db, scope, head, "OPERATOR_APPROVED")
            db.execute("UPDATE calendar33_heads SET payload=? WHERE scope=?",
                       (json.dumps(head, sort_keys=True), scope))
            return head["generation"]

    def approved(self, scope):
        head = self.head(scope)
        if not head:
            return None, None
        if head.get("blocked") or not head.get("approved_id"):
            return None, head
        p = self.proposal(head["approved_id"])
        if (not p or p.get("scope") != scope or p.get("material") != head.get("approved_material")
                or not head.get("approved_at_msc")):
            return None, head
        for doc in p["sources"]:
            if self.document(doc["sha256"]) is None:
                return None, head
        return (p, head), head
