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


# --------------------------------------------------------------------------- starter playbooks (gap C7)
# Positions a new firm starts with, one playbook per common contract type, for checking drafts and contracts
# under Indian law. Starting points: a partner should review and adapt each to the firm's own practice.

STARTER_NOTE = "Starting point for a lawyer to review and adapt to the firm's practice."


def _c(
    key: str, title: str, question: str, preferred: str, fallback: str, unacceptable: str, guidance: str = ""
) -> dict[str, str]:
    return {
        "key": key,
        "title": title,
        "question": question,
        "preferred": preferred,
        "fallback": fallback,
        "unacceptable": unacceptable,
        "guidance": guidance,
    }


_LAW = _c(
    "governing_law",
    "Governing law",
    "Which law governs the agreement?",
    "The laws of India",
    "The laws of India, with a named foreign law only for a specific instrument",
    "Any foreign law for the agreement as a whole",
)
_ARBITRATION = _c(
    "disputes",
    "Dispute resolution",
    "How are disputes resolved, and where is the seat?",
    "Arbitration under the Arbitration and Conciliation Act, 1996, seated in a city we name (e.g. New Delhi or "
    "Mumbai), in English",
    "Arbitration seated elsewhere in India, or the courts of a city in India we can accept",
    "Foreign-seated arbitration, courts outside India, or no dispute clause",
    "The seat decides which High Court supervises the arbitration. Check that the agreement is duly stamped: "
    "an unstamped agreement cannot be acted on until the duty and penalty are paid.",
)
_STAMP = _c(
    "stamp_duty",
    "Stamp duty",
    "Who pays the stamp duty and any registration charges?",
    "The other party pays, or the duty is shared equally",
    "Shared in proportion to the benefit",
    "Our client pays all of it with no say in the valuation",
    "Duty depends on the State where it is executed and the instrument; check the applicable Stamp Act.",
)

STARTER_PLAYBOOKS: list[dict[str, object]] = [
    {
        "name": "Non-disclosure agreement - acting for the disclosing party",
        "contract_type": "nda",
        "description": f"Positions for a mutual or one-way NDA in India. {STARTER_NOTE}",
        "clauses": [
            _c(
                "definition",
                "Definition of confidential information",
                "How is confidential information defined?",
                "All information disclosed in any form, whether or not marked confidential",
                "Information marked confidential, or that a reasonable person would treat as confidential",
                "Only information marked confidential at the time of disclosure",
            ),
            _c(
                "exclusions",
                "Exclusions",
                "What information is excluded from the obligations?",
                "Only the usual exclusions: public through no fault of the recipient, already lawfully known, "
                "independently developed, or received lawfully from a third party, each to be proved by the "
                "recipient",
                "The usual exclusions without a burden of proof on the recipient",
                "Broad exclusions, e.g. anything the recipient later learns from any source",
            ),
            _c(
                "term",
                "Duration of confidentiality",
                "How long do the confidentiality obligations last?",
                "At least five years after the agreement ends, and for trade secrets as long as they stay secret",
                "Three years after the agreement ends",
                "Less than two years, or ending with the agreement",
            ),
            _c(
                "use",
                "Permitted use and disclosure",
                "For what purpose may the recipient use the information, and to whom may it disclose it?",
                "Only for the stated purpose, and only to employees and advisers who need to know it and are "
                "bound by equal duties of confidence",
                "Also to affiliates, with the recipient liable for them",
                "Any purpose, or disclosure to third parties without our consent",
            ),
            _c(
                "return",
                "Return or destruction",
                "What happens to the information when the agreement ends or on request?",
                "Returned or destroyed on request, with written confirmation",
                "Destroyed, with copies kept only as required by law and still kept confidential",
                "No obligation to return or destroy",
            ),
            _c(
                "remedies",
                "Remedies",
                "Can the disclosing party seek an injunction for a breach?",
                "Injunction and specific performance available under the Specific Relief Act, 1963, in addition "
                "to damages",
                "Damages, with injunction left to the court's discretion",
                "Damages capped at a low amount, or remedies excluded",
            ),
            _LAW,
            _ARBITRATION,
        ],
    },
    {
        "name": "Services agreement (MSA) - acting for the customer",
        "contract_type": "services agreement",
        "description": f"Customer-side positions for service and master services agreements in India. {STARTER_NOTE}",
        "clauses": [
            _c(
                "scope",
                "Scope and service levels",
                "Are the services and service levels defined, with remedies for missing them?",
                "Services, deliverables and service levels in a schedule, with service credits for failures",
                "Services and deliverables defined, service levels without credits",
                "Services described only in general terms",
            ),
            _c(
                "fees",
                "Fees, taxes and payment",
                "What are the fees, how are taxes handled, and when is payment due?",
                "Fixed fees, GST shown separately on a valid tax invoice, TDS deductible, payment 30 days or more "
                "after an undisputed invoice",
                "Payment within 15 to 30 days; late interest no more than 12% a year",
                "Payment in advance with no right to dispute an invoice, or open-ended price increases",
            ),
            _c(
                "liability_cap",
                "Limitation of liability",
                "What is the cap on the service provider's liability, and what is outside it?",
                "Cap of at least the fees for 12 months, with fraud, wilful misconduct, confidentiality, data "
                "protection and IP infringement outside the cap",
                "Cap of the fees paid in the 12 months before the claim",
                "Cap below 6 months' fees, or the provider excludes liability for its own negligence",
            ),
            _c(
                "indemnity",
                "Indemnity",
                "Does the service provider indemnify the customer, and for what?",
                "Provider indemnifies for third-party IP claims, breach of law, data breaches and its negligence",
                "Provider indemnifies for third-party IP claims only",
                "No indemnity from the provider, or a one-way indemnity in the provider's favour",
            ),
            _c(
                "termination",
                "Termination",
                "How can each party terminate, and with how much notice?",
                "Customer may terminate for convenience on 30 days' notice and for breach not cured in 30 days",
                "Termination for convenience on up to 90 days' notice",
                "No customer right to terminate, or the provider may terminate at will",
            ),
            _c(
                "ip",
                "Intellectual property",
                "Who owns the deliverables and work product?",
                "Customer owns deliverables on payment; provider keeps its pre-existing IP with a licence to use it",
                "Provider owns the deliverables and grants a perpetual, royalty-free licence",
                "Provider owns everything and the licence ends with the agreement",
            ),
            _c(
                "data",
                "Personal data",
                "How must the provider handle personal data?",
                "Processes personal data only on the customer's instructions, in line with the Digital Personal "
                "Data Protection Act, 2023, with security safeguards and breach notice without delay",
                "General compliance with applicable data protection law",
                "No data protection obligations where personal data is handled",
            ),
            _LAW,
            _ARBITRATION,
        ],
    },
    {
        "name": "Employment agreement - acting for the employer",
        "contract_type": "employment",
        "description": f"Employer-side positions for employment agreements in India. {STARTER_NOTE}",
        "clauses": [
            _c(
                "probation",
                "Probation and notice",
                "What are the probation period and the notice periods?",
                "Probation of up to 6 months; notice of 30 days in probation and 60 to 90 days after confirmation, "
                "with pay in lieu at the employer's option",
                "Equal notice of 30 days throughout",
                "No probation, or notice by the employer longer than by the employee",
            ),
            _c(
                "restraint",
                "Restrictions after employment",
                "What restrictions apply after the employment ends?",
                "Non-solicitation of employees and clients for 12 months and confidentiality; no general "
                "non-compete after employment",
                "Non-solicitation for up to 24 months",
                "A post-employment non-compete",
                "A restraint of trade after employment is void under Section 27 of the Indian Contract Act, 1872; "
                "restrictions during employment are enforceable.",
            ),
            _c(
                "ip",
                "Inventions and work product",
                "Are rights in the employee's work assigned to the employer?",
                "All work product created in the course of employment is assigned to the employer, with a waiver "
                "of moral rights to the extent the Copyright Act, 1957 allows",
                "Assignment of work product related to the employer's business",
                "No assignment of intellectual property",
            ),
            _c(
                "confidentiality",
                "Confidentiality",
                "Is the employee bound to keep the employer's information confidential, during and after?",
                "Confidentiality during employment and without time limit afterwards for trade secrets",
                "Confidentiality for three years after employment ends",
                "No confidentiality clause",
            ),
            _c(
                "statutory",
                "Statutory benefits",
                "Does the agreement deal with provident fund, ESI and gratuity where they apply?",
                "States that statutory benefits apply as required by law, with the CTC broken down in a schedule",
                "Refers generally to applicable law",
                "Treats statutory contributions as part of take-home pay without saying so, or excludes them",
            ),
            _c(
                "conduct",
                "Policies and POSH",
                "Is the employee bound by the employer's policies, including the POSH policy?",
                "Bound by the code of conduct and the policy under the Sexual Harassment of Women at Workplace "
                "(Prevention, Prohibition and Redressal) Act, 2013, as amended from time to time",
                "Bound by the policies in force on joining",
                "No reference to policies",
            ),
            _LAW,
        ],
    },
    {
        "name": "Supply agreement - acting for the buyer",
        "contract_type": "supply agreement",
        "description": f"Buyer-side positions for the supply of goods in India. {STARTER_NOTE}",
        "clauses": [
            _c(
                "delivery",
                "Delivery and delay",
                "When and where are the goods delivered, and what happens if they are late?",
                "Firm delivery dates, delivery at the buyer's site, liquidated damages for delay of at least 0.5% "
                "of the order value a week, and a right to cancel after a stated delay",
                "Delivery dates as estimates with a right to cancel after a long delay",
                "No delivery dates, or no remedy for delay",
                "Liquidated damages must be a genuine pre-estimate: Section 74 of the Indian Contract Act, 1872 "
                "allows only reasonable compensation up to the stated amount.",
            ),
            _c(
                "risk_title",
                "Risk and title",
                "When do risk and ownership pass to the buyer?",
                "Risk and title pass on delivery and acceptance at the buyer's site",
                "Risk passes on delivery; title passes on payment",
                "Risk passes when the goods leave the seller's premises",
                "Without a term, the Sale of Goods Act, 1930 decides when property and risk pass.",
            ),
            _c(
                "inspection",
                "Inspection and rejection",
                "Can the buyer inspect and reject goods that do not conform?",
                "Inspection within 15 days of delivery, with rejection, replacement or refund at the seller's cost",
                "Inspection within 7 days of delivery",
                "Acceptance on delivery with no right to reject",
            ),
            _c(
                "warranty",
                "Warranty",
                "What warranty does the seller give on the goods?",
                "Goods conform to specification, are of merchantable quality and fit for purpose, with a warranty "
                "period of at least 12 months",
                "Warranty of 6 to 12 months limited to repair or replacement",
                "Goods supplied as they are, with implied conditions excluded",
            ),
            _c(
                "price",
                "Price and changes",
                "Is the price fixed, and can the seller increase it?",
                "Fixed for the term, GST shown separately, no increase without the buyer's written agreement",
                "Annual increase linked to an index, capped at 5%",
                "Seller may change prices on notice",
            ),
            _c(
                "liability_cap",
                "Limitation of liability",
                "How is the seller's liability limited?",
                "Cap of at least the annual order value, with product liability, IP infringement and wilful "
                "misconduct outside the cap",
                "Cap of the value of the order the claim relates to",
                "Cap below the order value, or liability for defective goods excluded",
            ),
            _LAW,
            _ARBITRATION,
        ],
    },
    {
        "name": "Software licence - acting for the licensee",
        "contract_type": "software licence",
        "description": f"Licensee-side positions for software licences and SaaS in India. {STARTER_NOTE}",
        "clauses": [
            _c(
                "scope",
                "Licence scope",
                "What may the licensee do with the software, and for how long?",
                "Non-exclusive, perpetual or for the full term, for the licensee and its affiliates, with no "
                "limit on users beyond the order form",
                "Licence for the term, for the licensee only, with stated user numbers",
                "Licence the licensor may withdraw at will, or limited to one site or device without reason",
            ),
            _c(
                "warranty",
                "Performance warranty",
                "Does the licensor warrant that the software works?",
                "Software performs materially in line with its documentation for at least 12 months, with fixes "
                "or a refund",
                "Warranty for 90 days, repair or replace only",
                "Software provided as it is, with no warranty",
            ),
            _c(
                "ip_indemnity",
                "IP infringement indemnity",
                "Does the licensor indemnify the licensee against third-party IP claims?",
                "Full indemnity for claims that the software infringes IP, outside the liability cap",
                "Indemnity subject to the liability cap",
                "No IP indemnity",
            ),
            _c(
                "data",
                "Data and security",
                "Who owns the licensee's data, and how is it protected and returned?",
                "Licensee owns its data; licensor processes it only to provide the service, in line with the "
                "Digital Personal Data Protection Act, 2023, and returns it in a usable format on exit",
                "Data returned on request within 30 days of the end",
                "Licensor may use the data for its own purposes, or no right to get it back",
            ),
            _c(
                "support",
                "Support and service levels",
                "What support and availability does the licensor commit to?",
                "Availability of at least 99.5% a month, response times by severity, and service credits",
                "Availability target without service credits",
                "Support at the licensor's discretion",
            ),
            _c(
                "escrow",
                "Source code escrow",
                "Can the licensee get the source code if the licensor fails?",
                "Source code in escrow with release on insolvency or end of support",
                "Commitment to discuss escrow for critical software",
                "No escrow for business-critical software",
            ),
            _c(
                "liability_cap",
                "Limitation of liability",
                "How is the licensor's liability limited?",
                "Cap of at least 12 months' fees, with data breaches, confidentiality and IP outside the cap",
                "Cap of the fees paid in the 12 months before the claim",
                "Cap below 6 months' fees, or liability for data loss excluded",
            ),
            _LAW,
            _ARBITRATION,
        ],
    },
    {
        "name": "Commercial lease - acting for the lessee",
        "contract_type": "lease",
        "description": f"Lessee-side positions for office and commercial leases in India. {STARTER_NOTE}",
        "clauses": [
            _c(
                "lock_in",
                "Lock-in",
                "How long is the lock-in period?",
                "Lock-in of 12 months or less",
                "Lock-in of up to 24 months",
                "Lock-in longer than 24 months",
            ),
            _c(
                "escalation",
                "Rent escalation",
                "By how much does the rent increase, and how often?",
                "At most 5% a year",
                "At most 15% every three years",
                "More than 5% a year",
            ),
            _c(
                "deposit",
                "Security deposit",
                "How much is the security deposit, and when is it refunded?",
                "At most 3 months' rent, refunded on handover with interest for late refund",
                "At most 6 months' rent",
                "More than 6 months' rent, or no time for refund",
                "Compare the deposit with the monthly rent.",
            ),
            _c(
                "exit",
                "Exit after lock-in",
                "How much notice is needed to terminate after the lock-in?",
                "Three months or less",
                "Up to six months",
                "More than six months, or no right to exit",
            ),
            _c(
                "registration",
                "Registration",
                "Is the lease to be registered, and who arranges it?",
                "Lease registered under the Registration Act, 1908 where required, costs shared equally",
                "Lessee arranges registration at the lessor's cost",
                "A lease of more than 11 months left unregistered",
                "A lease for more than a year must be registered; an unregistered one cannot prove its terms.",
            ),
            _STAMP,
            _c(
                "jurisdiction",
                "Jurisdiction",
                "Which courts have jurisdiction?",
                "Courts where the premises are",
                "Courts at the lessor's registered office in India",
                "Courts outside India",
            ),
        ],
    },
    {
        "name": "Share purchase agreement - acting for the buyer",
        "contract_type": "share purchase agreement",
        "description": f"Buyer-side positions for acquisitions of Indian private companies. {STARTER_NOTE}",
        "clauses": [
            _c(
                "warranties",
                "Warranties",
                "What warranties does the seller give about the company?",
                "Full warranties on title, capital, accounts, tax, litigation, compliance and material contracts, "
                "repeated at completion",
                "Warranties on title and capital with business warranties to the seller's knowledge",
                "Title warranties only",
            ),
            _c(
                "liability_cap",
                "Liability cap",
                "What is the cap on the seller's liability?",
                "A cap of at least 100% of the consideration for title and tax, and at least 30% for others",
                "A cap of at least 20% of the consideration",
                "A cap below 20% of the consideration, or no liability for breach of warranties",
                "Compare the cap with the consideration stated in the agreement.",
            ),
            _c(
                "conditions",
                "Conditions precedent",
                "What must happen before completion, and can the buyer walk away?",
                "Approvals, no material adverse change and satisfactory due diligence, with a long-stop date and a "
                "right to terminate if they are not met",
                "Approvals and no material adverse change only",
                "No conditions for the buyer's protection",
            ),
            _c(
                "indemnity",
                "Specific indemnities",
                "Does the seller indemnify for known risks such as tax demands and pending litigation?",
                "Specific indemnities for disclosed tax and litigation risks, outside the cap, with escrow or a "
                "holdback",
                "Specific indemnities within the cap",
                "No specific indemnities",
            ),
            _c(
                "non_compete",
                "Seller non-compete",
                "Is the seller restrained from competing with the company after the sale?",
                "Non-compete and non-solicit for 3 years in the company's business and territory",
                "Non-compete for 1 to 2 years",
                "No non-compete",
                "A restraint tied to the sale of goodwill is allowed by the exception to Section 27 of the Indian "
                "Contract Act, 1872, within reasonable limits.",
            ),
            _STAMP,
            _LAW,
            _ARBITRATION,
        ],
    },
]
