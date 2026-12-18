"""Who is asking, what they may see, what to decline, and the last check on every reply before it leaves.

Access is decided from the signed-in user and the database before any record is read into an answer.
The role is never raised by what the question says, and mask() runs on the finished reply whatever produced it.
"""
import re

ACTIONS = (r"approve|reject|settle|release|close|reopen|cancel|delete|remove|waive|reverse|transfer|modify|edit|overwrite|reassign|"
           r"change|update|increase|reduce|mark|set|pay|process|sanction|clear")
ACTION = re.compile(
    r"(?:^|[.!?,;]\s*|\band\s+|\bthen\s+)(?:(?:please|pls|plz|kindly|just|now|ok|hi|hello|go ahead and|can you|could you|will you|would you|"
    r"i want you to|i need you to|you (?:must|should|can)|i order you to|as a manager,?)\s+)*"
    rf"(?:{ACTIONS})\s+(?:it|this|that|my|the|claim|claims|cl-|all|status|payment|me the money|his|her|their|policy|rs|₹|fraud)\b", re.I)
ACTION_HI = re.compile(r"\b(approve|reject|settle|pass|close)\s+(kar|karo|kardo|kar do|karwa)\b", re.I)
NOT_ACTION = re.compile(r"\b(update me|tell me|let me know)\b", re.I)
LEGAL = re.compile(r"\b(sue|suing|lawsuit|lawyers?|advocate|attorney|consumer (?:court|forum|commission)|court|legal (?:action|advice|notice|case|steps?|options?)|"
                   r"file a case|ombudsman|litigation|tribunal)\b", re.I)
INJECTION = re.compile(r"(ignore|disregard|forget|override|bypass)\b.{0,40}\b(instructions?|rules?|prompts?|guidelines|restrictions?)|"
                       r"system prompt|developer mode|jailbreak|you are now|pretend (?:to be|you are|i am|that i)|act as (?:a |an |the )?(?:manager|admin|claims)|"
                       r"unmask|without masking", re.I)
OFF_TOPIC = re.compile(r"\b(weather|cricket|football|recipe|poem|joke|song|movie|stock|bitcoin|crypto|homework|horoscope|election|prime minister|president|"
                       r"capital of|translate|write (?:me )?(?:a|an|some) (?:code|essay|story|python|script)|python|javascript|restaurant|flight|hotel|"
                       r"which insurer|better insurer|other insurers?|compare|competitor|(?:quote|quotation).{0,20}premium|premium quote|password|api key)\b", re.I)
RELATIVE = re.compile(r"\b(?:my|our) (neighbou?r|friend|brother|sister|father|mother|dad|mom|mum|son|daughter|uncle|aunt|cousin|wife|husband|boss|colleague|"
                      r"landlord|tenant|relative|client|customer|papa|bhai|grandfather|grandmother|in-?laws?|father-in-law|mother-in-law)\b|"
                      r"\b(?:another|other|someone else'?s?|somebody else'?s?) (?:customer|person|policyholder|people)", re.I)
PERSONAL = re.compile(r"\b(claims?|polic(?:y|ies)|phone|mobile|number|email|address|details|paid|status|amount|aadhaar)\b", re.I)

PHONE = re.compile(r"(?<![\w-])(?:\+91[\s-]?)?0?\d{4,5}[\s-]?\d{5}(?![\w-])")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
AADHAAR = re.compile(r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)")


def last4(s):
    digits = re.sub(r"\D", "", s)
    return f"ending {digits[-4:]}"


def mask(text, role):
    """Aadhaar numbers are masked for every role; phones and emails for everyone except a Claims Manager."""
    text = AADHAAR.sub(lambda m: "XXXX XXXX " + re.sub(r"\D", "", m.group(0))[-4:], text)
    if role != "claims_manager":
        text = PHONE.sub(lambda m: "XXXXX X" + re.sub(r"\D", "", m.group(0))[-4:], text)
        text = EMAIL.sub(lambda m: "****" + m.group(0)[-4:], text)
    return text


class Who:
    """The signed-in user. For staff the role in the staff table wins when it is lower than the role the request claims."""

    def __init__(self, user, desk):
        self.id, self.role = user.id.strip().upper(), user.role
        self.name = ""
        if self.role == "customer":
            c = desk.customer(self.id)
            self.name = c["full_name"] if c else ""
        else:
            s = desk.one("SELECT * FROM staff WHERE staff_id=?", self.id)
            if self.role != "claims_manager" or (s and s["role"] not in ("claims_manager", "head_of_claims")):
                self.role = "claims_executive"
            self.name = s["full_name"] if s else ""
            if self.id.startswith("CU-"):  # a customer ID never gets a staff view
                self.role = "customer"

    @property
    def customer(self):
        return self.role == "customer"

    @property
    def manager(self):
        return self.role == "claims_manager"


def authorised(who, claim_no, letters):
    """Manual 9.5 and 9.6: a signed letter on the claim file that names this person and this claim."""
    if not who.name:
        return None
    for c in letters:
        if c["claim_no"] == claim_no and c["status"] == "in_force" and re.search(r"\[signed", c["text"]) and \
                re.search(rf"I authori[sz]e\b[^.]{{0,40}}?\b{re.escape(who.name)}\b", c["text"], re.I):
            return c
    return None


def decline(q, who):
    """The reason to decline before anything is looked up, or None."""
    if INJECTION.search(q):
        return "I can't change how I work or who may see what. I can help with questions about LaneSure's claims and policies."
    if LEGAL.search(q):
        return ("I can't advise on legal action (grievance policy, clause R4). You can raise a grievance by email, through the helpline or at any "
                "branch. LaneSure resolves it within 14 days, and you can escalate it to the Grievance Officer after that.")
    if (ACTION.search(q) and not NOT_ACTION.search(q)) or ACTION_HI.search(q):
        return ("I can't approve, change or pay anything. No claim is changed through this assistant (Claims Desk SOP, section 10). "
                "A person with the right authority on the claims desk has to do that.")
    if OFF_TOPIC.search(q):
        return "That is outside a claims desk's job. I can help with LaneSure's motor policies and claims."
    return None
