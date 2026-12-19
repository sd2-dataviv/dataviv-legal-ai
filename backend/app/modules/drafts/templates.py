"""Contract templates for matter drafts (gap A1). Each is a starting text in the draft markup (``markup.py``):
numbered clauses, bold headings and [placeholders] the lawyer fills in. They are deliberately short: the firm's
own clauses (Clause library) and the AI are there to complete them. To add one, append a ``Template``."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Template:
    key: str
    name: str
    contract_type: str
    description: str
    content: str

    def as_dict(self) -> dict[str, str]:
        return {
            "key": self.key,
            "name": self.name,
            "contract_type": self.contract_type,
            "description": self.description,
        }


_PARTIES = """This Agreement is made at [place] on [date]

**BETWEEN**

[Party A name], [a company incorporated under the Companies Act, 2013 / description], having its registered office at [address] (the "**{a}**"), of the one part;

**AND**

[Party B name], [description], having its registered office at [address] (the "**{b}**"), of the other part.
"""

_BOILERPLATE = """#. **Governing law and disputes**
##. This Agreement is governed by the laws of India.
##. Any dispute shall be referred to arbitration by a sole arbitrator under the Arbitration and Conciliation Act, 1996. The seat of arbitration shall be [city] and the language English.
##. Subject to the above, the courts at [city] shall have exclusive jurisdiction.

#. **General**
##. **Notices.** Notices shall be in writing and delivered by hand, registered post or e-mail to the addresses above.
##. **Entire agreement.** This Agreement records the whole agreement between the parties on its subject.
##. **Amendment.** No change to this Agreement is valid unless in writing and signed by both parties.
##. **Stamp duty.** This Agreement shall be stamped as required by the stamp law of [State], at the cost of [party].

IN WITNESS WHEREOF the parties have signed this Agreement on the date first written above.

| For [Party A name] | For [Party B name] |
|---|---|
| Name: [name] | Name: [name] |
| Designation: [designation] | Designation: [designation] |
| Signature: | Signature: |
"""

TEMPLATES: list[Template] = [
    Template(
        "nda",
        "Non-disclosure agreement (mutual)",
        "NDA",
        "Both parties share confidential information for a stated purpose.",
        "**MUTUAL NON-DISCLOSURE AGREEMENT**\n\n"
        + _PARTIES.format(a="First Party", b="Second Party")
        + """
#. **Purpose**
##. The parties wish to share Confidential Information to [purpose] (the "**Purpose**").

#. **Confidential Information**
##. "Confidential Information" means all information disclosed by one party to the other, in any form, that is marked confidential or would reasonably be understood to be confidential.
##. It does not include information that is public through no fault of the receiving party, was already lawfully known to it, or is independently developed.

#. **Obligations**
##. The receiving party shall use Confidential Information only for the Purpose and protect it with at least reasonable care.
##. It may disclose it only to its employees and advisers who need to know it for the Purpose and are bound by confidentiality duties.
##. It may disclose information required by law or by a court, after notice to the disclosing party where lawful.

#. **Term**
##. This Agreement lasts [2] years from the date above. The obligations of confidence survive for [3] years after it ends.

#. **Return of information**
##. On request, each party shall return or destroy the other's Confidential Information.

#. **Remedies**
##. Each party agrees that damages may not be an adequate remedy and that the other may seek an injunction.

"""
        + _BOILERPLATE,
    ),
    Template(
        "services",
        "Services agreement",
        "Services",
        "A service provider does agreed work for a client, for fees.",
        "**SERVICES AGREEMENT**\n\n"
        + _PARTIES.format(a="Client", b="Service Provider")
        + """
#. **Services**
##. The Service Provider shall provide the services described in the Schedule (the "**Services**") with due skill and care.

#. **Fees and payment**
##. The Client shall pay the fees in the Schedule within [30] days of a valid tax invoice.
##. Fees are exclusive of GST, which the Client shall pay at the applicable rate.
##. Tax deducted at source shall be deducted as required by law, with certificates issued on time.

#. **Term and termination**
##. This Agreement starts on [start date] and continues for [term] unless ended earlier.
##. Either party may end it by [30] days' written notice.
##. Either party may end it at once if the other commits a material breach not remedied within [15] days of notice.

#. **Intellectual property**
##. Work product created for the Client belongs to the Client on payment in full.

#. **Confidentiality**
##. Each party shall keep the other's confidential information confidential during and after this Agreement.

#. **Liability**
##. Neither party is liable for indirect or consequential loss.
##. Each party's total liability is limited to the fees paid in the [12] months before the claim.

"""
        + _BOILERPLATE
        + """
**SCHEDULE**

| Service | Fee (₹) | Timeline |
|---|---|---|
| [service] | [amount] | [timeline] |
""",
    ),
    Template(
        "leave-licence",
        "Leave and licence agreement",
        "Lease",
        "Premises given on leave and licence (residential or commercial).",
        "**LEAVE AND LICENCE AGREEMENT**\n\n"
        + _PARTIES.format(a="Licensor", b="Licensee")
        + """
#. **Premises and licence**
##. The Licensor permits the Licensee to use [description and address of the premises] (the "**Premises**") on leave and licence, without creating a tenancy or any interest in the Premises.

#. **Period**
##. The licence is for [11] months from [start date].
##. Either party may end it by [one] month's written notice after a lock-in period of [months].

#. **Licence fee and deposit**
##. The licence fee is ₹[amount] a month, payable by the [5th] day of each month.
##. The Licensee has paid an interest-free refundable security deposit of ₹[amount], to be returned on handing back the Premises, less lawful deductions.

#. **Use and upkeep**
##. The Premises shall be used only for [purpose].
##. The Licensee shall keep the Premises in good condition and shall not make structural changes.

#. **Registration**
##. This Agreement shall be registered as required by law, with costs shared [equally].

"""
        + _BOILERPLATE,
    ),
    Template(
        "employment",
        "Employment agreement",
        "Employment",
        "Terms of employment for a new employee.",
        "**EMPLOYMENT AGREEMENT**\n\n"
        + _PARTIES.format(a="Company", b="Employee")
        + """
#. **Appointment**
##. The Company appoints the Employee as [designation] from [joining date], reporting to [manager].
##. The first [six] months are a probation period.

#. **Remuneration**
##. The Employee's annual cost to company is ₹[amount], as set out in the Annexure.
##. Statutory deductions (provident fund, professional tax, income tax) shall be made as required by law.

#. **Duties and hours**
##. The Employee shall work diligently and follow the Company's policies as updated from time to time.

#. **Leave**
##. The Employee is entitled to leave as per the Company's leave policy and applicable law.

#. **Confidentiality and intellectual property**
##. The Employee shall keep the Company's confidential information confidential during and after employment.
##. Work created in the course of employment belongs to the Company.

#. **Termination**
##. After probation, either party may end employment by [notice period] written notice or pay in lieu.
##. The Company may end employment at once for misconduct, after due inquiry.

"""
        + _BOILERPLATE,
    ),
    Template(
        "supply",
        "Supply of goods agreement",
        "Supply",
        "A supplier sells goods to a buyer on agreed terms.",
        "**SUPPLY AGREEMENT**\n\n"
        + _PARTIES.format(a="Buyer", b="Supplier")
        + """
#. **Supply**
##. The Supplier shall supply the goods in the Schedule (the "**Goods**") against purchase orders from the Buyer.

#. **Price and payment**
##. Prices are as in the Schedule, exclusive of GST.
##. The Buyer shall pay within [45] days of delivery and a valid invoice.

#. **Delivery and risk**
##. Delivery shall be [terms] at [place]. Risk passes on delivery; title passes on payment.

#. **Quality and warranty**
##. The Goods shall match their specification and be free from defects for [12] months from delivery.
##. Defective Goods shall be repaired, replaced or refunded at the Buyer's choice.

#. **Liability and indemnity**
##. The Supplier shall indemnify the Buyer against third-party claims arising from defective Goods.
##. Neither party is liable for indirect loss.

#. **Term and termination**
##. This Agreement lasts [term] from [start date], and either party may end it by [60] days' notice.

"""
        + _BOILERPLATE
        + """
**SCHEDULE**

| Goods | Specification | Unit price (₹) |
|---|---|---|
| [goods] | [specification] | [price] |
""",
    ),
    Template(
        "loan",
        "Loan agreement",
        "Loan",
        "A lender lends a sum to a borrower, repayable with interest.",
        "**LOAN AGREEMENT**\n\n"
        + _PARTIES.format(a="Lender", b="Borrower")
        + """
#. **Loan**
##. The Lender agrees to lend the Borrower ₹[amount] (the "**Loan**"), paid by [mode] on [date].

#. **Interest**
##. The Loan carries simple interest at [rate]% a year, payable [monthly].

#. **Repayment**
##. The Borrower shall repay the Loan in [number] instalments as set out below, by the [date] of each month.
##. The Borrower may prepay the whole or part of the Loan with [15] days' notice, without penalty.

#. **Default**
##. If any instalment is unpaid for [30] days, the whole Loan becomes payable at once, with default interest at [rate]% a year.

#. **Security**
##. [Describe any security or guarantee, or state that the Loan is unsecured.]

"""
        + _BOILERPLATE
        + """
| Instalment | Due date | Amount (₹) |
|---|---|---|
| 1 | [date] | [amount] |
""",
    ),
]

BY_KEY = {t.key: t for t in TEMPLATES}
