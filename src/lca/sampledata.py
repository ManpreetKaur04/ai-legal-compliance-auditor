"""Synthetic sales agreements for demos and tests.

Two variants of the same fictional transaction. The defective one carries a
named list of seeded defects, which is what makes the test suite meaningful: the
assertion is not "the auditor found something", it is "the auditor found exactly
these findings and no others".

Every defect here is modelled on a real recurring failure:

* a disclosure omitted outright;
* a statutorily prescribed notice paraphrased rather than reproduced;
* a tax disclosure that names the tax and leaves the amount blank;
* a purported waiver of a non-waivable disclosure;
* discriminatory preference language;
* a missing signature block.

The compliant variant also contains a hyphen split across a line break
(``lead-\\nbased paint``), because that is how a real PDF renders it and a
checker that fails on it reports a false missing disclosure.
"""

from __future__ import annotations

from dataclasses import dataclass

_HEADER = """RESIDENTIAL PURCHASE AGREEMENT AND JOINT ESCROW INSTRUCTIONS

This Residential Purchase Agreement ("Agreement") is made and entered into
as of March 14, 2026, between MARIA ELENA VASQUEZ and DAVID CHEN VASQUEZ,
husband and wife as community property with right of survivorship
(collectively, "Seller"), and PRIYA RAMANATHAN, an unmarried woman
("Buyer").

SECTION 1. THE PROPERTY

1.1 Address. Seller agrees to sell and Buyer agrees to purchase the real
property located at 1487 Juniper Hollow Road, Ravensford, CA 95612 (the
"Property"), situated in the County of Almira, State of California.

1.2 Legal Description. Assessor's Parcel Number (APN) 084-221-017-000, more
particularly described as Lot 17, Block 4, Juniper Hollow Subdivision Unit
Two, as per map recorded in Book 212 of Maps, Page 44, Official Records of
Almira County.

1.3 Improvements. The Property is a single family detached dwelling of
approximately 2,140 square feet, originally constructed in 1962, together
with all fixtures and improvements thereon.

SECTION 2. PURCHASE PRICE AND DEPOSIT

2.1 Purchase Price. The total purchase price for the Property is
$1,285,000.00 (One Million Two Hundred Eighty-Five Thousand Dollars),
payable as set forth below.

2.2 Earnest Money. Within three (3) business days after mutual execution,
Buyer shall deposit earnest money in the amount of $38,550.00 with Almira
Title & Escrow Company ("Escrow Holder"), to be applied to the purchase
price at closing or disbursed as provided in Section 8.

2.3 Balance. The balance of $1,246,450.00 shall be paid in cash at closing,
of which Buyer intends to finance approximately $900,000.00.

SECTION 3. CLOSING

3.1 Closing Date. Closing shall occur on or before May 29, 2026, or within
five (5) business days after satisfaction of all contingencies, whichever is
earlier ("Close of Escrow").

3.2 Possession. Possession shall be delivered to Buyer at 6:00 p.m. on the
date of Close of Escrow.

SECTION 4. CONTINGENCIES

4.1 Financing Contingency. This Agreement is contingent upon Buyer obtaining
a loan commitment within twenty-one (21) days of the Effective Date. The
loan contingency shall be deemed satisfied unless Buyer delivers written
notice of inability to obtain financing within that period.

4.2 Inspection Contingency. Buyer shall have an inspection period of
seventeen (17) days from the Effective Date within which to conduct physical
inspections of the Property at Buyer's expense.

4.3 Appraisal Contingency. This Agreement is contingent upon the Property
appraising at not less than the purchase price.
"""

_SETTLEMENT = """SECTION 5. SETTLEMENT COSTS AND PRORATIONS

5.1 Closing Costs. Escrow fees shall be shared equally between the parties.
Seller shall pay the premium for the owner's policy of title insurance, the
county documentary transfer tax, and all costs of curing title defects.
Buyer shall pay all lender fees, recording fees for the deed of trust, and
the cost of any endorsements Buyer requests.

5.2 Closing Disclosure. The parties shall each review and approve the
settlement statement and, where applicable, the Closing Disclosure prepared
under 12 C.F.R. 1026.19(f) not later than three (3) business days prior to
Close of Escrow.

5.3 Prorations. Real property taxes, homeowners association dues, and
premiums for insurance being assumed shall be prorated as of the date of
Close of Escrow.
"""

_TRANSFER_TAX_GOOD = """SECTION 6. TRANSFER AND SPECIAL TAXES

6.1 Documentary Transfer Tax. The county documentary transfer tax on this
conveyance is $1,413.50, computed at $1.10 per $1,000.00 of consideration
pursuant to Cal. Rev. & Tax. Code 11911. The City of Ravensford imposes no
additional city conveyance tax. Said documentary transfer tax shall be paid
by Seller.

6.2 Supplemental Property Tax. Buyer is hereby notified that, because this
transaction constitutes a change of ownership, the Property will be
reassessed and a supplemental property tax bill will be issued which is not
included in any lender impound account established at closing. Buyer may
receive one or two supplemental tax bills depending on the date of Close of
Escrow.

6.3 Mello-Roos and Special Assessments. Seller represents that the Property
is not located within a Mello-Roos community facilities district and is not
subject to a 1915 Act special assessment district lien. Seller has requested
and shall deliver any applicable Notice of Special Tax.
"""

_TRANSFER_TAX_BAD = """SECTION 6. TRANSFER AND SPECIAL TAXES

6.1 Documentary Transfer Tax. The county documentary transfer tax on this
conveyance is $____________, computed pursuant to applicable law. Said tax
shall be paid by Seller.

6.2 Other Taxes. Any other transfer, conveyance or excise taxes shall be
allocated in accordance with local custom.
"""

_LEAD_GOOD = """SECTION 7. LEAD-BASED PAINT DISCLOSURE AND ACKNOWLEDGEMENT

7.1 Lead Warning Statement. Every purchaser of any interest in residential
real property on which a residential dwelling was built prior to 1978 is
notified that such property may present exposure to lead from lead-
based paint that may place young children at risk of developing lead
poisoning.

7.2 Seller's Disclosure. Seller has no knowledge of lead-based paint or
lead-based paint hazards in the housing, and has no reports or records
pertaining to lead-based paint or lead-based paint hazards in the housing.

7.3 Buyer's Acknowledgement. Buyer has received the federally approved
pamphlet "Protect Your Family From Lead In Your Home". Buyer has received a
ten (10) day opportunity to conduct a risk assessment or inspection of the
Property for the presence of lead-based paint hazards.

7.4 Certification of Accuracy. The parties have reviewed the information
above and certify, to the best of their knowledge, that the information they
have provided is true and accurate.

Buyer: ______________________________  Date: ______________

Seller: _____________________________  Date: ______________
"""

_DISCLOSURES_GOOD = """SECTION 8. CALIFORNIA STATUTORY DISCLOSURES

8.1 Transfer Disclosure Statement. Seller shall deliver to Buyer a completed
Real Estate Transfer Disclosure Statement in the form required by Cal. Civ.
Code 1102.6. Buyer shall have three (3) days after delivery in person, or
five (5) days after delivery by deposit in the mail, within which to
terminate this Agreement by written notice to Seller.

8.2 Natural Hazard Disclosure. Seller shall deliver a Natural Hazard
Disclosure Statement disclosing whether the Property lies within a special
flood hazard area, an area of potential flooding from dam inundation, a very
high fire hazard severity zone, a wildland fire area, an earthquake fault
zone, or a seismic hazard zone.

8.3 Notice Regarding Gang and Drug Activity and Sex Offender Registration.
Notice: Pursuant to Section 290.46 of the Penal Code, information about
specified registered sex offenders is made available to the public via an
Internet Web site maintained by the Department of Justice at
www.meganslaw.ca.gov. Depending on an offender's criminal history, this
information will include either the address at which the offender resides or
the community of residence and ZIP Code in which the offender resides.

8.4 Smoke Alarm and Carbon Monoxide Compliance. Seller represents that the
Property is in compliance with applicable law regarding the installation and
operability of smoke alarm devices and carbon monoxide detector devices.

8.5 Water-Conserving Plumbing Fixtures. Buyer is notified that, for
properties constructed prior to 1994, California law requires replacement of
noncompliant plumbing fixtures with water-conserving plumbing fixtures.
"""

_DISCLOSURES_BAD = """SECTION 7. STATE DISCLOSURES

7.1 Disclosure Waiver. Buyer, having independently inspected the Property
and being represented by counsel, waives receipt of the transfer disclosure
statement and accepts the Property in its present condition.

7.2 Sex Offender Information. Buyer is advised that information regarding
registered sex offenders may be available from local law enforcement
agencies upon request.

7.3 Smoke Alarms. Seller represents that a smoke detector is installed on
each level of the dwelling.

SECTION 8. GENERAL PROVISIONS

8.1 Neighbourhood Preference. Seller has expressed a desire to sell to a
family of the same religion as Seller, and Buyer acknowledges this
preference. Adults only.

8.2 As-Is Condition. Buyer accepts the Property AS-IS, WHERE-IS, with all
faults, and waives any and all lead-based paint disclosures Seller might
otherwise be obligated to provide.
"""

_FIRPTA = """SECTION 9. FIRPTA AND WITHHOLDING

9.1 Non-Foreign Status. Seller shall deliver at closing a certificate of
non-foreign status, signed under penalty of perjury, stating that Seller is
not a foreign person within the meaning of the Foreign Investment in Real
Property Tax Act, 26 U.S.C. 1445. If Seller fails to deliver such
certificate, Escrow Holder shall withhold from the purchase price the amount
required by law and remit it to the Internal Revenue Service.
"""

_SIGNATURES_GOOD = """SECTION 10. EXECUTION

10.1 Entire Agreement. This Agreement constitutes the entire agreement
between the parties and supersedes all prior negotiations.

10.2 Counterparts. This Agreement may be executed in counterparts, each of
which shall be deemed an original.

IN WITNESS WHEREOF, the parties have executed this Agreement as of the dates
written below.

BUYER:

______________________________________   Dated: ____________________
PRIYA RAMANATHAN

SELLER:

______________________________________   Dated: ____________________
MARIA ELENA VASQUEZ

______________________________________   Dated: ____________________
DAVID CHEN VASQUEZ

Listing Broker: Almira Coast Realty, Inc.   Agent: ____________________
"""

_SIGNATURES_BAD = """SECTION 9. EXECUTION

9.1 Entire Agreement. This Agreement constitutes the entire agreement
between the parties.

IN WITNESS WHEREOF, Buyer has executed this Agreement.

BUYER:

______________________________________   Dated: ____________________
PRIYA RAMANATHAN
"""


@dataclass(frozen=True)
class SeededDefect:
    """A defect placed on purpose, and the requirement that should catch it."""

    requirement_id: str
    description: str


COMPLIANT = "compliant_agreement.txt"
DEFECTIVE = "defective_agreement.txt"


def compliant_agreement() -> str:
    return "\n".join(
        [
            _HEADER,
            _SETTLEMENT,
            _TRANSFER_TAX_GOOD,
            _LEAD_GOOD,
            _DISCLOSURES_GOOD,
            _FIRPTA,
            _SIGNATURES_GOOD,
        ]
    )


def defective_agreement() -> str:
    # No lead-paint section at all, and no FIRPTA section.
    return "\n".join([_HEADER, _SETTLEMENT, _TRANSFER_TAX_BAD, _DISCLOSURES_BAD, _SIGNATURES_BAD])


#: What the auditor is expected to catch in :func:`defective_agreement`.
SEEDED_DEFECTS: tuple[SeededDefect, ...] = (
    SeededDefect(
        "FED-LEAD-001",
        "Lead-based paint disclosure omitted entirely for a 1962 dwelling, "
        "and the as-is clause purports to waive it",
    ),
    SeededDefect("FED-FAIRHOUSING-001", "Same-religion preference and 'adults only' language"),
    SeededDefect("FED-FIRPTA-001", "No FIRPTA certification or withholding provision"),
    SeededDefect(
        "CA-TDS-001",
        "Transfer Disclosure Statement purportedly waived, which Civ. Code "
        "1102.1(a) does not permit",
    ),
    SeededDefect("CA-NHD-001", "Natural Hazard Disclosure Statement absent"),
    SeededDefect(
        "CA-MEGAN-001",
        "Megan's Law notice paraphrased; the prescribed Department of "
        "Justice website reference is missing",
    ),
    SeededDefect(
        "CA-TRANSFERTAX-001", "Documentary transfer tax named but the amount is a blank rule"
    ),
    SeededDefect("CA-SUPPTAX-001", "Supplemental property tax notice absent"),
    SeededDefect("CA-MELLO-001", "Mello-Roos / special assessment disclosure absent"),
    SeededDefect("CORE-SIGNATURE-001", "No seller signature block"),
    SeededDefect(
        "CA-WATERFIXTURE-001",
        "Water-conserving plumbing fixture disclosure absent for a pre-1994 dwelling (advisory)",
    ),
)


def write_samples(directory) -> dict[str, str]:
    """Write both samples to ``directory`` and return {name: path}."""
    from pathlib import Path

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    written = {}
    for name, text in ((COMPLIANT, compliant_agreement()), (DEFECTIVE, defective_agreement())):
        path = directory / name
        path.write_text(text, encoding="utf-8")
        written[name] = str(path)
    return written


__all__ = [
    "COMPLIANT",
    "DEFECTIVE",
    "SEEDED_DEFECTS",
    "SeededDefect",
    "compliant_agreement",
    "defective_agreement",
    "write_samples",
]
