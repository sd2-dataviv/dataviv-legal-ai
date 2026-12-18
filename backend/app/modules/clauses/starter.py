"""Starter clauses for an Indian practice: a firm adds them once and adapts them. Starting points to review,
not advice; [placeholders] are for the drafter."""

STARTER: list[dict[str, str]] = [
    {
        "category": "Dispute resolution",
        "title": "Arbitration (seated in India)",
        "body": (
            "Any dispute arising out of or in connection with this Agreement shall be referred to and finally "
            "resolved by arbitration under the Arbitration and Conciliation Act, 1996. The tribunal shall consist "
            "of [a sole arbitrator / three arbitrators] appointed in accordance with that Act. The seat of "
            "arbitration shall be [New Delhi] and the language of the arbitration shall be English."
        ),
        "guidance": "Name the seat: it decides which High Court supervises the arbitration. Check the stamp "
        "duty payable on the agreement before relying on it in arbitration.",
    },
    {
        "category": "Dispute resolution",
        "title": "Governing law and jurisdiction",
        "body": (
            "This Agreement shall be governed by and construed in accordance with the laws of India. Subject to "
            "the arbitration clause, the courts at [New Delhi] shall have exclusive jurisdiction."
        ),
        "guidance": "Use with the arbitration clause, or alone where the parties choose the courts.",
    },
    {
        "category": "Confidentiality",
        "title": "Mutual confidentiality",
        "body": (
            "Each party shall keep confidential all information disclosed to it by the other party in connection "
            "with this Agreement and shall not disclose it to any third party, except to its employees and "
            "professional advisers who need to know it and are bound by duties of confidentiality, or as required "
            "by law or a court. This obligation shall survive for [three] years after this Agreement ends."
        ),
        "guidance": "Exclude information already public or independently developed if the other side asks.",
    },
    {
        "category": "Liability",
        "title": "Limitation of liability",
        "body": (
            "Neither party shall be liable for any indirect or consequential loss. Each party's total liability "
            "under this Agreement shall not exceed [the fees paid in the twelve months before the claim]. Nothing "
            "in this clause limits liability for fraud, wilful misconduct or breach of confidentiality."
        ),
        "guidance": "Check the cap against the firm's playbook for this contract type.",
    },
    {
        "category": "Liability",
        "title": "Indemnity",
        "body": (
            "[The Service Provider] shall indemnify [the Client] against all losses, claims and costs arising from "
            "any breach of this Agreement or any negligent act or omission of [the Service Provider], its "
            "employees or agents."
        ),
        "guidance": "An indemnity sits outside the liability cap unless the cap says otherwise.",
    },
    {
        "category": "Term and termination",
        "title": "Termination for breach",
        "body": (
            "Either party may terminate this Agreement by written notice if the other party commits a material "
            "breach and, where the breach can be remedied, fails to remedy it within [thirty] days of written "
            "notice requiring it to do so."
        ),
        "guidance": "",
    },
    {
        "category": "Term and termination",
        "title": "Termination for convenience",
        "body": "Either party may terminate this Agreement for any reason by giving [sixty] days' written notice.",
        "guidance": "Usually unacceptable for the party that has invested in the relationship.",
    },
    {
        "category": "General",
        "title": "Force majeure",
        "body": (
            "Neither party shall be liable for any delay or failure to perform caused by events beyond its "
            "reasonable control, including acts of God, epidemic, war, riot, fire, flood or acts of government, "
            "provided it notifies the other party promptly. If the event continues for more than [ninety] days, "
            "either party may terminate this Agreement by written notice."
        ),
        "guidance": "",
    },
    {
        "category": "General",
        "title": "Notices",
        "body": (
            "Any notice under this Agreement shall be in writing and delivered by hand, by registered post with "
            "acknowledgement due, or by e-mail to the addresses set out above, and shall take effect on receipt."
        ),
        "guidance": "",
    },
    {
        "category": "Data",
        "title": "Personal data",
        "body": (
            "Each party shall process personal data received under this Agreement only for its purposes and in "
            "accordance with the Digital Personal Data Protection Act, 2023 and the rules made under it, and shall "
            "keep it secure against unauthorised access."
        ),
        "guidance": "Add processing instructions where one party processes data on the other's behalf.",
    },
    {
        "category": "General",
        "title": "Stamp duty",
        "body": (
            "The stamp duty payable on this Agreement and any registration charges shall be borne by "
            "[the Lessee / the parties equally]."
        ),
        "guidance": "Unstamped or under-stamped agreements cannot be relied on until the duty and penalty are paid.",
    },
]
