"""The public demo's archive: made-up documents, notes and charts, as data.

Everything here is fictional and says so. The household is "the Example
household" (Alex, Sam and Robin Example) at Voorbeeldstraat 12, 1234 AB
Voorbeeldstad. Every sender is invented ("Example Energy", "Voorbeeld
Verzekeringen", "Demo Dental"), every email address is ``@example.com``,
the one bank account is :data:`DEMO_IBAN`, and every document carries a
small-print line saying it was made up for the demo. Nothing is derived from
a real archive: this repository is public.

Dates are written against :data:`ANCHOR_DATE`, the newest document's date.
The seeder (``library.demo.seed``) moves every date by the same whole number
of months so the archive always looks recent, and a body names its dates
through placeholders that :func:`expand` fills from the moved date:

* ``[[date]]``, ``[[date+N]]``, ``[[date-N]]``: a long date, N days on;
* ``[[month]]``, ``[[month+N]]``, ``[[month-N]]``: a month and year, N months on;
* ``[[year]]``, ``[[year+N]]``, ``[[year-N]]``: a year.

A body is plain text with a little markup the seeder renders into a PDF and
strips for the text layer it stores: ``# `` a letterhead, ``## `` a heading,
``| a | b |`` a table row (a run of rows is one table, its first row the
header), ``~ `` small print, and an empty line a paragraph break. Every
string is Latin-1, the range of the PDF core fonts: "EUR", not the euro sign.
"""

import calendar
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from library.charts.rule import Clause, Rule
from library.models import AmountKind, DocumentLanguage, Grain

#: The newest document's date. The seeder moves every date from here.
ANCHOR_DATE: date = date(2026, 11, 28)

#: The one bank account any document names: IBAN-shaped, and plainly not real.
DEMO_IBAN: str = "NL00 DEMO 0000 0000 00"

#: Cents, for :meth:`Decimal.quantize`.
CENT: Decimal = Decimal("0.01")

#: The household the archive belongs to, and its people.
HOUSEHOLD_NAME: str = "the Example household"
PEOPLE: tuple[str, ...] = ("Alex Example", "Sam Example", "Robin Example")

_ADDRESS: tuple[str, ...] = ("Voorbeeldstraat 12", "1234 AB Voorbeeldstad")

_FICTIONAL: Mapping[DocumentLanguage, str] = {
    DocumentLanguage.ENG: "~ This document is made up for the Library demo. "
    "Every name, address and number in it is fictional.",
    DocumentLanguage.NLD: "~ Dit document is verzonnen voor de demo van Library. "
    "Alle namen, adressen en nummers zijn fictief.",
}


@dataclass(frozen=True, slots=True)
class DemoAmount:
    """A document's amount: always a magnitude, its meaning in ``kind``."""

    value: Decimal
    kind: AmountKind
    currency: str = "EUR"


@dataclass(frozen=True, slots=True)
class DemoDocument:
    """One made-up document, rendered into a PDF at seed time."""

    #: Stable across seeds: ``extra["demo"]["key"]`` and the PDF's file name.
    key: str
    title: str
    #: A starter kind's slug (``households.seed.DEFAULT_KINDS``).
    kind: str
    sender: str
    document_date: date
    language: DocumentLanguage
    summary: str
    tags: tuple[str, ...]
    body: str
    amount: DemoAmount | None = None
    #: A value of the shipped ``category`` facet (``facets.seed``), for Spending.
    category: str | None = None
    recipient: str | None = None
    reference: str | None = None
    #: Days from the document's date to its due date, if it has one.
    due_days: int | None = None
    #: Days from the document's date to its expiry date, if it has one.
    expiry_days: int | None = None


@dataclass(frozen=True, slots=True)
class DemoNote:
    """One made-up note: a Markdown document the household wrote itself."""

    key: str
    title: str
    document_date: date
    language: DocumentLanguage
    summary: str
    tags: tuple[str, ...]
    body: str
    kind: str = "note"


@dataclass(frozen=True, slots=True)
class DemoChart:
    """One saved Spending question (``models.Chart``)."""

    name: str
    question_text: str
    #: A serialised :class:`library.charts.rule.Rule`.
    rule: Mapping[str, Any]
    default_grain: Grain
    default_split: str | None
    display_currency: str = "EUR"


# ------------------------------------------------------------- placeholders

_MONTHS: Mapping[DocumentLanguage, tuple[str, ...]] = {
    DocumentLanguage.ENG: tuple(calendar.month_name)[1:],
    DocumentLanguage.NLD: (
        "januari",
        "februari",
        "maart",
        "april",
        "mei",
        "juni",
        "juli",
        "augustus",
        "september",
        "oktober",
        "november",
        "december",
    ),
}

_PLACEHOLDER = re.compile(r"\[\[([a-z]+)([+-]\d+)?\]\]")


def add_months(day: date, months: int) -> date:
    """``day`` moved by whole months, clamped to the end of a shorter month."""
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    last = calendar.monthrange(year, month + 1)[1]
    return date(year, month + 1, min(day.day, last))


def long_date(day: date, language: DocumentLanguage) -> str:
    """``5 March 2026`` or ``5 maart 2026``."""
    return f"{day.day} {_MONTHS[language][day.month - 1]} {day.year}"


def expand(template: str, on: date, language: DocumentLanguage) -> str:
    """Fill ``template``'s placeholders from the document date ``on`` (module docstring)."""

    def fill(match: re.Match[str]) -> str:
        name, offset_text = match.group(1), match.group(2)
        offset = int(offset_text) if offset_text else 0
        if name == "date":
            return long_date(on + timedelta(days=offset), language)
        if name == "month":
            moved = add_months(on.replace(day=1), offset)
            return f"{_MONTHS[language][moved.month - 1]} {moved.year}"
        if name == "year":
            return str(on.year + offset)
        raise ValueError(f"unknown placeholder {match.group(0)!r}")

    return _PLACEHOLDER.sub(fill, template)


def format_money(value: Decimal, language: DocumentLanguage) -> str:
    """``EUR 1,234.56`` in English, ``EUR 1.234,56`` in Dutch."""
    english = f"{value:,.2f}"
    if language is DocumentLanguage.NLD:
        english = english.replace(",", "_").replace(".", ",").replace("_", ".")
    return f"EUR {english}"


def _lines(*lines: str) -> str:
    return "\n".join(lines)


def _address(name: str) -> str:
    return _lines(name, *_ADDRESS)


# -------------------------------------------------------------- energy bills

_ENERGY_SENDER = "Example Energy"
_ENERGY_FIXED = Decimal("18.50")
_ENERGY_NOTES: Mapping[int, str] = {
    6: "Summer is here: your usage is lower, and so is this month's statement.",
    7: "Going on holiday? Unplugging chargers and the second fridge saves energy while "
    "you are away.",
    8: "Your usage this month was the lowest of the year so far.",
    9: "The heating season starts soon. Bleeding your radiators helps them heat evenly.",
    10: "Colder evenings mean more gas for heating, so this statement is higher than last month's.",
    11: "Winter usage is now in full swing. Your monthly amount follows what you use.",
}


def _energy_bill(day: date, total: Decimal) -> DemoDocument:
    lang = DocumentLanguage.ENG
    net = (total / Decimal("1.21")).quantize(CENT)
    vat = total - net
    electricity = ((net - _ENERGY_FIXED) * Decimal("0.55")).quantize(CENT)
    gas = net - _ENERGY_FIXED - electricity
    kwh = int(electricity / Decimal("0.31"))
    cubic_metres = int(gas / Decimal("1.42"))
    reference = f"EE-{day:%y%m}-48213"
    money = format_money
    body = _lines(
        f"# {_ENERGY_SENDER}",
        "Example Energy B.V.  -  Demolaan 1, 9999 ZZ Voorbeeldstad",
        "service@example.com  -  www.example.com  -  Chamber of Commerce 00000000",
        "",
        _address("Alex Example"),
        "",
        "## Your energy statement for [[month-1]]",
        "",
        "Statement date: [[date]]",
        "Customer number: DEMO-100234",
        f"Statement number: {reference}",
        "Supply address: Voorbeeldstraat 12, 1234 AB Voorbeeldstad",
        "",
        "| Description | Usage | Amount |",
        f"| Electricity, single rate | {kwh} kWh | {money(electricity, lang)} |",
        f"| Gas | {cubic_metres} m3 | {money(gas, lang)} |",
        f"| Fixed delivery and network costs | 1 month | {money(_ENERGY_FIXED, lang)} |",
        f"| VAT 21% | | {money(vat, lang)} |",
        f"| Total due | | {money(total, lang)} |",
        "",
        f"We will collect {money(total, lang)} by direct debit from account {DEMO_IBAN} on "
        "or after [[date+14]]. You do not need to do anything.",
        "",
        _ENERGY_NOTES[day.month],
        "",
        "Questions about this statement? Mail service@example.com and quote your customer "
        "number. We answer within two working days.",
        "",
        _FICTIONAL[lang],
    )
    return DemoDocument(
        key=f"energy-{day:%Y-%m}",
        title="Example Energy statement [[month-1]]",
        kind="utility-bill",
        sender=_ENERGY_SENDER,
        document_date=day,
        language=lang,
        summary=f"Monthly electricity and gas statement for [[month-1]]: {money(total, lang)}, "
        "collected by direct debit.",
        tags=("energy",),
        body=body,
        amount=DemoAmount(total, AmountKind.PAYMENT_DUE),
        category="energy",
        recipient="Alex Example",
        reference=reference,
        due_days=14,
    )


# --------------------------------------------------------------- water bills

_WATER_SENDER = "Waterbedrijf Voorbeeld"


def _water_bill(day: date, cubic_metres: int, total: Decimal) -> DemoDocument:
    lang = DocumentLanguage.NLD
    net = (total / Decimal("1.09")).quantize(CENT)
    vat = total - net
    standing = Decimal("14.60")
    usage = net - standing
    reference = f"WV-{day:%Y%m}-0815"
    money = format_money
    body = _lines(
        f"# {_WATER_SENDER}",
        "Waterweg 3  -  9999 ZZ Voorbeeldstad  -  klantenservice@example.com",
        "",
        _address("Sam Example"),
        "",
        "## Kwartaalnota drinkwater",
        "",
        "Notadatum: [[date]]",
        "Klantnummer: DEMO-55120",
        f"Notanummer: {reference}",
        "Periode: [[month-3]] tot en met [[month-1]]",
        "",
        "| Omschrijving | Hoeveelheid | Bedrag |",
        f"| Waterverbruik | {cubic_metres} m3 | {money(usage, lang)} |",
        f"| Vastrecht | 3 maanden | {money(standing, lang)} |",
        f"| Btw 9% | | {money(vat, lang)} |",
        f"| Totaal te betalen | | {money(total, lang)} |",
        "",
        f"Wij schrijven {money(total, lang)} rond [[date+14]] af van rekening {DEMO_IBAN}.",
        "",
        "Uw verbruik is vergelijkbaar met dat van een huishouden van drie personen. Een "
        "lekkende kraan kost al snel duizenden liters per jaar: controleer af en toe de "
        "watermeter als alle kranen dicht zijn.",
        "",
        _FICTIONAL[lang],
    )
    return DemoDocument(
        key=f"water-{day:%Y-%m}",
        title="Kwartaalnota drinkwater [[month-1]]",
        kind="utility-bill",
        sender=_WATER_SENDER,
        document_date=day,
        language=lang,
        summary=f"Kwartaalnota voor drinkwater: {cubic_metres} m3 verbruikt, "
        f"{money(total, lang)} via automatische incasso.",
        tags=("water",),
        body=body,
        amount=DemoAmount(total, AmountKind.PAYMENT_DUE),
        category="water",
        recipient="Sam Example",
        reference=reference,
        due_days=14,
    )


# ------------------------------------------------------------ grocery receipts

_GROCER = "Voorbeeld Supermarkt"


def _receipt(day: date, items: tuple[tuple[str, str], ...]) -> DemoDocument:
    lang = DocumentLanguage.NLD
    total = sum((Decimal(price) for _, price in items), Decimal(0))
    vat = (total - total / Decimal("1.09")).quantize(CENT)
    money = format_money
    rows = [f"| {name} | {money(Decimal(price), lang)} |" for name, price in items]
    body = _lines(
        f"# {_GROCER}",
        "Filiaal Voorbeeldstad-Centrum  -  Marktplein 7  -  9999 ZZ Voorbeeldstad",
        "",
        "## Kassabon",
        "",
        f"Datum: [[date]]  -  Kassa 3  -  Bon {day:%y%m%d}-0042",
        "",
        "| Artikel | Prijs |",
        *rows,
        f"| Totaal | {money(total, lang)} |",
        "",
        f"Betaald met pinpas: {money(total, lang)}",
        f"Waarvan btw 9%: {money(vat, lang)}",
        f"Aantal artikelen: {len(items)}",
        "",
        "Bedankt voor uw bezoek en tot ziens! Bewaar deze bon als garantiebewijs. Ruilen "
        "kan binnen 14 dagen met de kassabon.",
        "",
        _FICTIONAL[lang],
    )
    return DemoDocument(
        key=f"groceries-{day:%Y-%m}",
        title=f"Kassabon {_GROCER} [[date]]",
        kind="receipt",
        sender=_GROCER,
        document_date=day,
        language=lang,
        summary=f"Boodschappen bij {_GROCER}: {len(items)} artikelen, {money(total, lang)} "
        "betaald met pinpas.",
        tags=("groceries",),
        body=body,
        amount=DemoAmount(total, AmountKind.PAYMENT_MADE),
    )


# ------------------------------------------------------------ one-off documents

_INSURER = "Voorbeeld Verzekeringen"

_INSURANCE_POLICY = DemoDocument(
    key="insurance-policy",
    title="Polisblad woonhuis- en inboedelverzekering",
    kind="contract",
    sender=_INSURER,
    document_date=date(2025, 7, 1),
    language=DocumentLanguage.NLD,
    summary="Polis voor de woonhuis- en inboedelverzekering van Voorbeeldstraat 12, met een "
    "jaarpremie van EUR 486,00 en een eigen risico van EUR 250,00.",
    tags=("insurance", "home"),
    amount=DemoAmount(Decimal("486.00"), AmountKind.PAYMENT_DUE),
    category="insurance",
    recipient="Alex Example",
    reference="POL-2025-0071",
    due_days=30,
    expiry_days=365,
    body=_lines(
        f"# {_INSURER}",
        "Polisweg 10  -  9999 ZZ Voorbeeldstad  -  polis@example.com  -  KvK 00000000",
        "",
        _address("Alex Example"),
        "",
        "## Polisblad woonhuis- en inboedelverzekering",
        "",
        "Polisnummer: POL-2025-0071",
        "Ingangsdatum: [[date]]",
        "Contractvervaldatum: [[date+365]]",
        "Verzekerd adres: Voorbeeldstraat 12, 1234 AB Voorbeeldstad",
        "Verzekeringnemer: Alex Example",
        "",
        "| Dekking | Verzekerd bedrag | Premie per jaar |",
        "| Woonhuis (herbouwwaarde) | EUR 385.000,00 | EUR 298,00 |",
        "| Inboedel | EUR 75.000,00 | EUR 156,00 |",
        "| Glas | volledig | EUR 32,00 |",
        "| Totaal jaarpremie | | EUR 486,00 |",
        "",
        "Eigen risico per gebeurtenis: EUR 250,00. Bij storm geldt geen eigen risico.",
        "",
        "Deze verzekering dekt schade aan uw woning en inboedel door onder meer brand, "
        "storm, inbraak en waterschade. Schade door achterstallig onderhoud is niet "
        "verzekerd. De volledige voorwaarden staan in de bijgevoegde polisvoorwaarden, "
        "versie WI-2025.",
        "",
        f"De jaarpremie van EUR 486,00 wordt rond [[date+30]] afgeschreven van rekening "
        f"{DEMO_IBAN}. De verzekering wordt na de contractvervaldatum stilzwijgend met "
        "een jaar verlengd, tenzij u of wij de verzekering opzeggen.",
        "",
        "Schade melden? Mail schade@example.com binnen drie dagen na de gebeurtenis en "
        "vermeld uw polisnummer.",
        "",
        _FICTIONAL[DocumentLanguage.NLD],
    ),
)

_INSURANCE_RENEWAL = DemoDocument(
    key="insurance-renewal",
    title="Verlenging woonhuis- en inboedelverzekering",
    kind="letter",
    sender=_INSURER,
    document_date=date(2026, 6, 10),
    language=DocumentLanguage.NLD,
    summary="Aankondiging dat de woonhuis- en inboedelverzekering per 1 juli met een jaar "
    "wordt verlengd; de jaarpremie stijgt naar EUR 512,40.",
    tags=("insurance", "home"),
    amount=DemoAmount(Decimal("512.40"), AmountKind.PAYMENT_DUE),
    category="insurance",
    recipient="Alex Example",
    reference="POL-2025-0071",
    due_days=30,
    body=_lines(
        f"# {_INSURER}",
        "Polisweg 10  -  9999 ZZ Voorbeeldstad  -  polis@example.com",
        "",
        _address("Alex Example"),
        "",
        "Voorbeeldstad, [[date]]",
        "Betreft: verlenging polis POL-2025-0071",
        "",
        "Beste Alex Example,",
        "",
        "Uw woonhuis- en inboedelverzekering loopt binnenkort een jaar. Wij verlengen de "
        "verzekering automatisch met een jaar. U hoeft daarvoor niets te doen.",
        "",
        "Door hogere herstelkosten in de bouw stijgt de premie met ruim 5 procent. Ook het "
        "verzekerde bedrag van uw woonhuis gaat mee omhoog, zodat u goed verzekerd blijft.",
        "",
        "| Dekking | Oude premie | Nieuwe premie |",
        "| Woonhuis | EUR 298,00 | EUR 314,10 |",
        "| Inboedel | EUR 156,00 | EUR 164,40 |",
        "| Glas | EUR 32,00 | EUR 33,90 |",
        "| Totaal per jaar | EUR 486,00 | EUR 512,40 |",
        "",
        f"De nieuwe jaarpremie van EUR 512,40 schrijven wij rond [[date+30]] af van "
        f"rekening {DEMO_IBAN}.",
        "",
        "Wilt u de verzekering niet verlengen? Laat het ons dan voor de vervaldatum weten "
        "via polis@example.com. Opzeggen kan daarna ook, met een opzegtermijn van een "
        "maand.",
        "",
        "Met vriendelijke groet,",
        "",
        "Afdeling Particulieren",
        _INSURER,
        "",
        _FICTIONAL[DocumentLanguage.NLD],
    ),
)

_DENTAL_INVOICE = DemoDocument(
    key="dental-invoice",
    title="Demo Dental invoice for a check-up and cleaning",
    kind="invoice",
    sender="Demo Dental",
    document_date=date(2026, 2, 27),
    language=DocumentLanguage.ENG,
    summary="Invoice from Demo Dental for Sam Example's periodic check-up, two bitewing "
    "X-rays and a cleaning: EUR 112.50, due within 30 days.",
    tags=("health",),
    amount=DemoAmount(Decimal("112.50"), AmountKind.PAYMENT_DUE),
    category="healthcare",
    recipient="Sam Example",
    reference="DD-2026-0311",
    due_days=30,
    body=_lines(
        "# Demo Dental",
        "Family dental practice  -  Tandenlaan 5, 9999 ZZ Voorbeeldstad",
        "reception@example.com  -  practice code DEMO-0001",
        "",
        _address("Sam Example"),
        "",
        "## Invoice",
        "",
        "Invoice number: DD-2026-0311",
        "Invoice date: [[date]]",
        "Patient: Sam Example, date of birth 01-01-1985",
        "Treating dentist: Dr. A. Placeholder",
        "",
        "| Date | Treatment | Amount |",
        "| [[date-6]] | Periodic check-up | EUR 28.40 |",
        "| [[date-6]] | Bitewing X-rays (2) | EUR 34.10 |",
        "| [[date-6]] | Cleaning, 20 minutes | EUR 50.00 |",
        "| | Total | EUR 112.50 |",
        "",
        f"Please pay EUR 112.50 within 30 days, by [[date+30]], to account {DEMO_IBAN}, "
        "quoting invoice number DD-2026-0311.",
        "",
        "Dental care is not part of the basic health insurance for adults. If you have "
        "supplementary dental cover, send this invoice to your insurer: most policies "
        "reimburse check-ups and cleanings in full or in part.",
        "",
        "Your next check-up is due in six months. We will send you a reminder.",
        "",
        _FICTIONAL[DocumentLanguage.ENG],
    ),
)

_DENTAL_REFUND = DemoDocument(
    key="dental-refund",
    title="Vergoeding tandartskosten",
    kind="letter",
    sender=_INSURER,
    document_date=date(2026, 3, 20),
    language=DocumentLanguage.NLD,
    summary="Voorbeeld Verzekeringen vergoedt EUR 78,50 van de tandartsnota van Demo "
    "Dental uit de aanvullende tandartsverzekering.",
    tags=("health", "insurance"),
    amount=DemoAmount(Decimal("78.50"), AmountKind.REFUND),
    category="healthcare",
    recipient="Sam Example",
    reference="DECL-2026-1187",
    body=_lines(
        f"# {_INSURER}",
        "Zorgweg 2  -  9999 ZZ Voorbeeldstad  -  declaraties@example.com",
        "",
        _address("Sam Example"),
        "",
        "Voorbeeldstad, [[date]]",
        "Betreft: uw declaratie DECL-2026-1187",
        "",
        "Beste Sam Example,",
        "",
        "Wij hebben uw declaratie van Demo Dental, nota DD-2026-0311, beoordeeld. Hieronder "
        "ziet u wat wij vergoeden uit uw aanvullende tandartsverzekering.",
        "",
        "| Behandeling | Gedeclareerd | Vergoed |",
        "| Periodieke controle | EUR 28,40 | EUR 28,40 |",
        "| Bitewing-foto's (2) | EUR 34,10 | EUR 25,10 |",
        "| Gebitsreiniging | EUR 50,00 | EUR 25,00 |",
        "| Totaal | EUR 112,50 | EUR 78,50 |",
        "",
        f"Wij maken EUR 78,50 binnen vijf werkdagen over naar rekening {DEMO_IBAN}. Het "
        "restant van EUR 34,00 betaalt u zelf aan de tandarts.",
        "",
        "Van uw jaarlijkse vergoeding voor tandzorg is na deze declaratie nog EUR 171,50 "
        "over. Het overzicht staat ook in uw persoonlijke omgeving op onze website.",
        "",
        "Met vriendelijke groet,",
        "Team Declaraties, " + _INSURER,
        "",
        _FICTIONAL[DocumentLanguage.NLD],
    ),
)

_RENTAL_CONTRACT = DemoDocument(
    key="rental-contract",
    title="Huurovereenkomst Voorbeeldstraat 12",
    kind="contract",
    sender="Voorbeeld Woningbeheer",
    document_date=date(2025, 6, 20),
    language=DocumentLanguage.NLD,
    summary="Huurovereenkomst voor onbepaalde tijd voor de woning aan Voorbeeldstraat 12, "
    "met een kale huur van EUR 1.350,00 per maand en een waarborgsom van twee maanden.",
    tags=("home", "housing"),
    category="housing",
    recipient="Alex Example",
    reference="HO-2025-0012",
    body=_lines(
        "# Voorbeeld Woningbeheer",
        "Verhuurlaan 8  -  9999 ZZ Voorbeeldstad  -  verhuur@example.com  -  KvK 00000000",
        "",
        "## Huurovereenkomst woonruimte",
        "",
        "Contractnummer: HO-2025-0012",
        "",
        "De ondergetekenden:",
        "",
        "Voorbeeld Woningbeheer B.V., gevestigd te Voorbeeldstad, hierna te noemen "
        "verhuurder, en Alex Example en Sam Example, wonende te Voorbeeldstad, hierna te "
        "noemen huurder, komen het volgende overeen.",
        "",
        "## Artikel 1. Het gehuurde",
        "Verhuurder verhuurt aan huurder de zelfstandige woning aan de Voorbeeldstraat 12, "
        "1234 AB Voorbeeldstad, bestaande uit een woonkamer, open keuken, drie slaapkamers, "
        "badkamer, berging en tuin. Bij deze overeenkomst hoort een proces-verbaal van "
        "oplevering met foto's van de staat van de woning.",
        "",
        "## Artikel 2. Duur",
        "De overeenkomst gaat in op [[date+11]] en geldt voor onbepaalde tijd. Huurder kan "
        "opzeggen met een opzegtermijn van een maand. Verhuurder kan alleen opzeggen op de "
        "gronden die de wet noemt.",
        "",
        "## Artikel 3. Huurprijs en betaling",
        "",
        "| Onderdeel | Per maand |",
        "| Kale huur | EUR 1.350,00 |",
        "| Voorschot servicekosten | EUR 45,00 |",
        "| Totaal | EUR 1.395,00 |",
        "",
        "Huurder betaalt het totaalbedrag voor de eerste dag van elke maand op rekening "
        f"{DEMO_IBAN} onder vermelding van het contractnummer. De servicekosten worden "
        "jaarlijks afgerekend.",
        "",
        "## Artikel 4. Huurverhoging",
        "De huurprijs kan jaarlijks per 1 juli worden aangepast, binnen de wettelijke "
        "grenzen. Verhuurder kondigt een verhoging ten minste twee maanden van tevoren "
        "schriftelijk aan.",
        "",
        "## Artikel 5. Waarborgsom",
        "Huurder betaalt bij aanvang een waarborgsom van EUR 2.700,00. Verhuurder betaalt "
        "de waarborgsom binnen veertien dagen na het einde van de huur terug, verminderd "
        "met wat huurder dan nog verschuldigd is.",
        "",
        "## Artikel 6. Onderhoud",
        "Klein dagelijks onderhoud komt voor rekening van huurder, zoals het vervangen van "
        "kraanleertjes en het ontluchten van radiatoren. Groot onderhoud, zoals het dak, "
        "de gevel en de cv-ketel, komt voor rekening van verhuurder. Huurder meldt gebreken "
        "zo snel mogelijk via verhuur@example.com.",
        "",
        "## Artikel 7. Gebruik",
        "Huurder gebruikt de woning alleen om zelf in te wonen. Onderverhuur is niet "
        "toegestaan zonder schriftelijke toestemming van verhuurder. Huisdieren zijn "
        "toegestaan, mits zij geen overlast veroorzaken.",
        "",
        "## Artikel 8. Oplevering",
        "Bij het einde van de huur levert huurder de woning op in de staat die in het "
        "proces-verbaal van oplevering is beschreven, behoudens normale slijtage. Een week "
        "voor de oplevering volgt een voorinspectie.",
        "",
        "Aldus overeengekomen en in tweevoud ondertekend te Voorbeeldstad op [[date]].",
        "",
        "| Verhuurder | Huurder |",
        "| Voorbeeld Woningbeheer B.V. | Alex Example en Sam Example |",
        "| namens deze: J. Voorbeeld | handtekening op origineel |",
        "",
        _FICTIONAL[DocumentLanguage.NLD],
    ),
)

_PAYSLIP = DemoDocument(
    key="payslip",
    title="Loonstrook [[month]]",
    kind="other",
    sender="Voorbeeld Werkgever B.V.",
    document_date=date(2026, 10, 24),
    language=DocumentLanguage.NLD,
    summary="Loonstrook van Sam Example voor [[month]]: bruto EUR 4.250,00, netto "
    "EUR 3.214,56 na loonheffing en pensioenpremie.",
    tags=("work", "salary"),
    amount=DemoAmount(Decimal("3214.56"), AmountKind.NONE),
    category="employment",
    recipient="Sam Example",
    reference="LS-2026-10",
    body=_lines(
        "# Voorbeeld Werkgever B.V.",
        "Werkstraat 21  -  9999 ZZ Voorbeeldstad  -  salarisadministratie@example.com",
        "",
        "## Loonstrook [[month]]",
        "",
        "Werknemer: Sam Example  -  Personeelsnummer: 000123",
        "Functie: Projectleider  -  Dienstverband: 36 uur per week",
        "Periode: [[month]]  -  Betaaldatum: [[date]]",
        "",
        "| Omschrijving | Bedrag |",
        "| Bruto salaris | EUR 4.250,00 |",
        "| Reiskostenvergoeding (onbelast) | EUR 96,00 |",
        "| Pensioenpremie werknemer | EUR -212,50 |",
        "| Loonheffing | EUR -918,94 |",
        "| Netto uit te betalen | EUR 3.214,56 |",
        "",
        f"Het nettobedrag van EUR 3.214,56 is overgemaakt naar rekening {DEMO_IBAN}.",
        "",
        "| Cumulatieven dit jaar | Bedrag |",
        "| Fiscaal loon | EUR 40.375,00 |",
        "| Ingehouden loonheffing | EUR 9.189,40 |",
        "| Opgebouwd vakantiegeld (8%) | EUR 3.400,00 |",
        "",
        "Verlofsaldo: 86 uur. Het vakantiegeld wordt in mei uitbetaald. Vragen over je "
        "loonstrook? Mail salarisadministratie@example.com.",
        "",
        _FICTIONAL[DocumentLanguage.NLD],
    ),
)

_TAX_ASSESSMENT = DemoDocument(
    key="municipal-tax",
    title="Aanslag gemeentelijke belastingen [[year]]",
    kind="letter",
    sender="Gemeente Voorbeeldstad",
    document_date=date(2026, 2, 28),
    language=DocumentLanguage.NLD,
    summary="Aanslag gemeentelijke belastingen voor [[year]]: onroerendezaakbelasting, "
    "afvalstoffenheffing en rioolheffing, samen EUR 684,20, te betalen in tien termijnen.",
    tags=("tax", "home"),
    amount=DemoAmount(Decimal("684.20"), AmountKind.ASSESSMENT),
    category="tax",
    recipient="Alex Example",
    reference="AJ-2026-004417",
    due_days=60,
    body=_lines(
        "# Gemeente Voorbeeldstad",
        "Afdeling Belastingen  -  Raadhuisplein 1  -  9999 ZZ Voorbeeldstad",
        "belastingen@example.com",
        "",
        _address("Alex Example"),
        "",
        "## Aanslagbiljet gemeentelijke belastingen [[year]]",
        "",
        "Aanslagnummer: AJ-2026-004417",
        "Dagtekening: [[date]]",
        "Object: Voorbeeldstraat 12, 1234 AB Voorbeeldstad",
        "WOZ-waarde op 1 januari [[year-1]]: EUR 412.000",
        "",
        "| Belastingsoort | Grondslag | Bedrag |",
        "| Onroerendezaakbelasting eigenaren | EUR 412.000 x 0,07583% | EUR 312,40 |",
        "| Afvalstoffenheffing | meerpersoonshuishouden | EUR 298,80 |",
        "| Rioolheffing | per aansluiting | EUR 73,00 |",
        "| Totaal aanslag | | EUR 684,20 |",
        "",
        f"U betaalt in tien maandelijkse termijnen van EUR 68,42 via automatische incasso "
        f"van rekening {DEMO_IBAN}. De eerste termijn wordt rond [[date+30]] "
        "afgeschreven.",
        "",
        "Bent u het niet eens met de WOZ-waarde of met deze aanslag? Dan kunt u binnen zes "
        "weken na de dagtekening bezwaar maken via belastingen@example.com. Vermeld uw "
        "aanslagnummer en de reden van uw bezwaar.",
        "",
        "Kunt u de aanslag niet betalen? Mogelijk komt u in aanmerking voor "
        "kwijtschelding. Vraag dit aan binnen drie maanden na de dagtekening.",
        "",
        _FICTIONAL[DocumentLanguage.NLD],
    ),
)

_SCHOOL_TRIP = DemoDocument(
    key="school-trip",
    title="Schoolreis groep 6",
    kind="letter",
    sender="Basisschool De Voorbeeldtuin",
    document_date=date(2026, 9, 2),
    language=DocumentLanguage.NLD,
    summary="Brief van Basisschool De Voorbeeldtuin over de schoolreis van groep 6 naar "
    "een natuurpark, met een ouderbijdrage van EUR 45,00.",
    tags=("school",),
    amount=DemoAmount(Decimal("45.00"), AmountKind.PAYMENT_DUE),
    recipient="Robin Example",
    reference="SR-G6-2026",
    due_days=21,
    body=_lines(
        "# Basisschool De Voorbeeldtuin",
        "Schoolpad 4  -  9999 ZZ Voorbeeldstad  -  administratie@example.com",
        "",
        "Aan de ouders en verzorgers van Robin Example, groep 6",
        "",
        "Voorbeeldstad, [[date]]",
        "Betreft: schoolreis groep 6",
        "",
        "Beste ouders en verzorgers,",
        "",
        "Op [[date+23]] gaat groep 6 op schoolreis naar een natuurpark in de buurt. We "
        "vertrekken om 8.30 uur met de bus vanaf school en zijn rond 16.00 uur weer terug. "
        "De kinderen doen een speurtocht door het bos, bezoeken de kinderboerderij en "
        "spelen in de grote speeltuin.",
        "",
        "Wat neemt uw kind mee?",
        "- een lunchpakket en iets te drinken",
        "- regenkleding en stevige schoenen",
        "- geen snoep en geen telefoon",
        "",
        "| Ouderbijdrage schoolreis | Bedrag |",
        "| Bus, entree en begeleiding | EUR 45,00 |",
        "",
        f"Wilt u de ouderbijdrage van EUR 45,00 voor [[date+21]] overmaken naar rekening "
        f"{DEMO_IBAN}, onder vermelding van SR-G6-2026 en de naam van uw kind? Is de "
        "bijdrage een probleem? Neem dan gerust contact op met de leerkracht: niemand "
        "blijft thuis vanwege geld.",
        "",
        "We zoeken nog twee ouders die mee willen als begeleider. Aanmelden kan via "
        "administratie@example.com.",
        "",
        "Met vriendelijke groet,",
        "Juf Voorbeeld en meester Demo, leerkrachten groep 6",
        "",
        _FICTIONAL[DocumentLanguage.NLD],
    ),
)

_BOILER_SERVICE = DemoDocument(
    key="boiler-service",
    title="Factuur onderhoud cv-ketel",
    kind="invoice",
    sender="Voorbeeld Installatietechniek",
    document_date=date(2026, 4, 8),
    language=DocumentLanguage.NLD,
    summary="Factuur voor het jaarlijkse onderhoud van de cv-ketel, inclusief voorrijkosten "
    "en het vervangen van een filter: EUR 149,00.",
    tags=("home",),
    amount=DemoAmount(Decimal("149.00"), AmountKind.PAYMENT_DUE),
    category="housing",
    recipient="Alex Example",
    reference="VI-26-0417",
    due_days=14,
    body=_lines(
        "# Voorbeeld Installatietechniek",
        "Monteursweg 6  -  9999 ZZ Voorbeeldstad  -  planning@example.com  -  KvK 00000000",
        "",
        _address("Alex Example"),
        "",
        "## Factuur",
        "",
        "Factuurnummer: VI-26-0417",
        "Factuurdatum: [[date]]",
        "Werkadres: Voorbeeldstraat 12, 1234 AB Voorbeeldstad",
        "Toestel: Demo Comfort HR 28, bouwjaar 2019",
        "",
        "| Omschrijving | Aantal | Bedrag |",
        "| Jaarlijks onderhoud cv-ketel | 1 | EUR 89,00 |",
        "| Voorrijkosten | 1 | EUR 18,14 |",
        "| Filter vervangen | 1 | EUR 16,00 |",
        "| Subtotaal | | EUR 123,14 |",
        "| Btw 21% | | EUR 25,86 |",
        "| Totaal | | EUR 149,00 |",
        "",
        "Bevindingen: de ketel is gereinigd en afgesteld. De CO-meting was in orde en de "
        "waterdruk is bijgevuld tot 1,8 bar. Advies: laat de ketel over een jaar weer "
        "onderhouden.",
        "",
        f"Graag binnen 14 dagen betalen op rekening {DEMO_IBAN} onder vermelding van het "
        "factuurnummer.",
        "",
        _FICTIONAL[DocumentLanguage.NLD],
    ),
)

_SOFTWARE_INVOICE = DemoDocument(
    key="software-subscription",
    title="Sample Notes Pro annual subscription",
    kind="invoice",
    sender="Sample Software Ltd.",
    document_date=date(2026, 8, 14),
    language=DocumentLanguage.ENG,
    summary="Invoice for one year of the Sample Notes Pro family plan: EUR 59.88 including "
    "VAT, paid by card.",
    tags=("software", "subscription"),
    amount=DemoAmount(Decimal("59.88"), AmountKind.PAYMENT_MADE),
    category="software",
    recipient="Alex Example",
    reference="SS-INV-000981",
    body=_lines(
        "# Sample Software Ltd.",
        "1 Example Road, Sampletown  -  billing@example.com",
        "",
        "## Invoice SS-INV-000981",
        "",
        "Invoice date: [[date]]",
        "Billed to: Alex Example, alex@example.com",
        "Plan: Sample Notes Pro, family plan (up to 5 people)",
        "Service period: [[date]] to [[date+364]]",
        "",
        "| Item | Quantity | Amount |",
        "| Sample Notes Pro family plan, 12 months | 1 | EUR 49.49 |",
        "| VAT 21% | | EUR 10.39 |",
        "| Total | | EUR 59.88 |",
        "",
        "Paid in full by card ending 0000 on [[date]]. Nothing more is due.",
        "",
        "Your plan renews automatically in a year. We will mail you two weeks before it "
        "renews; you can cancel at any time in your account settings, and you keep access "
        "until the end of the period you paid for.",
        "",
        _FICTIONAL[DocumentLanguage.ENG],
    ),
)

_BANK_STATEMENT = DemoDocument(
    key="bank-annual-statement",
    title="Sample Bank annual statement [[year-1]]",
    kind="other",
    sender="Sample Bank",
    document_date=date(2026, 1, 15),
    language=DocumentLanguage.ENG,
    summary="Sample Bank's annual statement for [[year-1]]: balances on 31 December and "
    "interest received, for the tax return.",
    tags=("bank", "tax"),
    amount=DemoAmount(Decimal("12480.33"), AmountKind.BALANCE),
    category="banking",
    recipient="Alex Example",
    reference="AS-77120",
    body=_lines(
        "# Sample Bank",
        "Bankplein 1  -  9999 ZZ Voorbeeldstad  -  support@example.com",
        "",
        _address("Alex Example and Sam Example"),
        "",
        "## Annual statement [[year-1]]",
        "",
        "Statement date: [[date]]",
        "Customer number: DEMO-SB-77120",
        "",
        "| Account | Balance on 31 December | Interest received |",
        f"| Joint current account {DEMO_IBAN} | EUR 3,215.08 | EUR 0.00 |",
        "| Savings account DEMO-SAVINGS-01 | EUR 9,265.25 | EUR 187.42 |",
        "| Total | EUR 12,480.33 | EUR 187.42 |",
        "",
        "You may need these figures for your tax return. The balances above are the "
        "values on 31 December [[year-1]]; the interest is what we paid out over the "
        "whole year.",
        "",
        "Fees charged in [[year-1]]: EUR 39.00 for the joint current account package "
        "(EUR 3.25 a month).",
        "",
        "Keep this statement with your tax records. You can download earlier annual "
        "statements in the app under Documents.",
        "",
        _FICTIONAL[DocumentLanguage.ENG],
    ),
)

_WARRANTY = DemoDocument(
    key="warranty-washer",
    title="Warranty certificate Demo Wash 800",
    kind="warranty",
    sender="Example Appliances",
    document_date=date(2025, 11, 14),
    language=DocumentLanguage.ENG,
    summary="Two-year manufacturer's warranty for the Demo Wash 800 washing machine, "
    "serial DW800-0000-0001, bought on [[date]].",
    tags=("appliances", "home"),
    recipient="Sam Example",
    reference="DW800-0000-0001",
    expiry_days=730,
    body=_lines(
        "# Example Appliances",
        "Customer care  -  care@example.com  -  www.example.com",
        "",
        "## Warranty certificate",
        "",
        "Product: Demo Wash 800 washing machine, 8 kg, 1400 rpm",
        "Serial number: DW800-0000-0001",
        "Date of purchase: [[date]]",
        "Bought by: Sam Example, Voorbeeldstraat 12, 1234 AB Voorbeeldstad",
        "Warranty ends: [[date+730]]",
        "",
        "| What is covered | Period |",
        "| Parts and labour | 2 years |",
        "| Motor | 10 years |",
        "| Drum bearings | 5 years |",
        "",
        "Example Appliances guarantees this product against defects in materials and "
        "workmanship for the periods above, starting on the date of purchase. Within the "
        "warranty we repair the machine at your home free of charge, or replace it if a "
        "repair is not possible.",
        "",
        "Not covered: damage from incorrect installation, use other than in a household, "
        "foreign objects in the drum or pump, and cosmetic damage. Keep your proof of "
        "purchase with this certificate.",
        "",
        "To make a claim, mail care@example.com with the serial number and a short "
        "description of the fault.",
        "",
        _FICTIONAL[DocumentLanguage.ENG],
    ),
)

_MANUAL = DemoDocument(
    key="manual-washer",
    title="Demo Wash 800 user manual (excerpt)",
    kind="manual",
    sender="Example Appliances",
    document_date=date(2025, 11, 14),
    language=DocumentLanguage.ENG,
    summary="Excerpt from the Demo Wash 800 user manual: programmes, the monthly descaling "
    "and drum-cleaning routine, and what the error codes mean.",
    tags=("appliances", "manual"),
    body=_lines(
        "# Example Appliances",
        "Demo Wash 800  -  user manual  -  excerpt, chapters 4 to 6",
        "",
        "## 4. Choosing a programme",
        "",
        "| Programme | Temperature | Duration |",
        "| Cotton | 40 to 90 C | 3 h 10 min |",
        "| Eco 40-60 | 40 C | 3 h 30 min |",
        "| Synthetics | 30 to 60 C | 1 h 50 min |",
        "| Quick 30 | 30 C | 30 min |",
        "| Wool | cold to 40 C | 1 h |",
        "",
        "Eco 40-60 cleans normally soiled cotton and mixed loads with the least energy. It "
        "runs longer because it heats the water slowly.",
        "",
        "## 5. Care and descaling",
        "",
        "Hard water leaves limescale on the heating element and in the drum. Run the "
        "descaling programme once a month, or every two weeks if your water is hard:",
        "",
        "1. Empty the drum and remove the detergent drawer.",
        "2. Pour 100 ml of descaling liquid into the main wash compartment.",
        "3. Choose Drum Clean, press Start and leave the door closed until the end.",
        "",
        "Clean the pump filter behind the small flap at the front every three months. Put "
        "a shallow tray underneath: some water will run out.",
        "",
        "## 6. Error codes",
        "",
        "| Code | Meaning | What to do |",
        "| E10 | No water coming in | Open the tap, check the inlet hose |",
        "| E20 | Water does not drain | Clean the pump filter |",
        "| E40 | Door not closed | Close the door firmly |",
        "| E90 | Electronics fault | Switch off for 1 minute, then call care |",
        "",
        _FICTIONAL[DocumentLanguage.ENG],
    ),
)


# ------------------------------------------------------------------- the set

_GROCERIES: tuple[tuple[date, tuple[tuple[str, str], ...]], ...] = (
    (
        date(2026, 9, 19),
        (
            ("Volkoren brood", "2.79"),
            ("Halfvolle melk 1 liter", "1.29"),
            ("Jonge kaas 500 g", "6.49"),
            ("Appels 1 kg", "2.99"),
            ("Koffiebonen 500 g", "7.95"),
            ("Pasta 500 g", "1.49"),
            ("Tomaten 500 g", "2.19"),
            ("Kipfilet 600 g", "8.99"),
            ("Yoghurt naturel 1 liter", "1.89"),
            ("Eieren 10 stuks", "3.29"),
            ("Waspoeder", "11.99"),
            ("Bloemen", "4.99"),
            ("Pindakaas", "3.15"),
            ("Bananen 1 kg", "1.99"),
        ),
    ),
    (
        date(2026, 10, 24),
        (
            ("Volkoren brood", "2.79"),
            ("Halfvolle melk 1 liter", "1.29"),
            ("Halfvolle melk 1 liter", "1.29"),
            ("Pompoen", "2.49"),
            ("Soepgroente", "1.99"),
            ("Rundergehakt 500 g", "6.29"),
            ("Rijst 1 kg", "2.69"),
            ("Mandarijnen 1 kg", "3.49"),
            ("Thee, 20 zakjes", "2.39"),
            ("Kaas belegen 500 g", "7.49"),
            ("Verjaardagstaart", "14.95"),
            ("Kaarsjes", "1.99"),
            ("Frisdrank 1,5 liter", "1.89"),
            ("Chips", "2.29"),
            ("Afwasmiddel", "2.49"),
            ("Toiletpapier 8 rollen", "4.99"),
            ("Hagelslag", "2.79"),
            ("Boter", "2.59"),
            ("Bananen 1 kg", "1.99"),
            ("Broccoli", "1.69"),
            ("Wortels 1 kg", "1.29"),
            ("Aardappelen 2 kg", "3.99"),
        ),
    ),
    (
        date(2026, 11, 28),
        (
            ("Volkoren brood", "2.79"),
            ("Halfvolle melk 1 liter", "1.29"),
            ("Boerenkool 500 g", "1.99"),
            ("Rookworst", "3.49"),
            ("Aardappelen 2 kg", "3.99"),
            ("Speculaas", "2.29"),
            ("Pepernoten", "1.99"),
            ("Mandarijnen 1 kg", "3.49"),
            ("Koffiebonen 500 g", "7.95"),
            ("Jonge kaas 500 g", "6.49"),
            ("Appels 1 kg", "2.99"),
            ("Chocoladeletter", "2.95"),
            ("Eieren 10 stuks", "3.29"),
            ("Yoghurt naturel 1 liter", "1.89"),
            ("Café crème koekjes", "2.59"),
            ("Bananen 1 kg", "1.99"),
        ),
    ),
)

_ENERGY: tuple[tuple[date, str], ...] = (
    (date(2026, 6, 5), "96.40"),
    (date(2026, 7, 5), "88.15"),
    (date(2026, 8, 5), "84.70"),
    (date(2026, 9, 5), "91.30"),
    (date(2026, 10, 5), "118.60"),
    (date(2026, 11, 5), "142.85"),
)

#: The made-up documents, oldest first.
DOCUMENTS: tuple[DemoDocument, ...] = tuple(
    sorted(
        (
            *(_energy_bill(day, Decimal(total)) for day, total in _ENERGY),
            _water_bill(date(2026, 4, 12), 31, Decimal("38.20")),
            _water_bill(date(2026, 10, 12), 36, Decimal("41.75")),
            *(_receipt(day, items) for day, items in _GROCERIES),
            _INSURANCE_POLICY,
            _INSURANCE_RENEWAL,
            _DENTAL_INVOICE,
            _DENTAL_REFUND,
            _RENTAL_CONTRACT,
            _PAYSLIP,
            _TAX_ASSESSMENT,
            _SCHOOL_TRIP,
            _BOILER_SERVICE,
            _SOFTWARE_INVOICE,
            _BANK_STATEMENT,
            _WARRANTY,
            _MANUAL,
        ),
        key=lambda document: (document.document_date, document.key),
    )
)

#: The household's own notes.
NOTES: tuple[DemoNote, ...] = (
    DemoNote(
        key="note-energy-contracts",
        title="Comparing energy contracts",
        document_date=date(2026, 10, 18),
        language=DocumentLanguage.ENG,
        summary="Alex's notes comparing a fixed and a variable energy contract before the "
        "winter, with the monthly amounts from the last statements.",
        tags=("energy",),
        body="\n".join(
            (
                "# Comparing energy contracts",
                "",
                "Our contract with Example Energy is variable. Before the winter we looked "
                "at whether a fixed contract would be cheaper.",
                "",
                "## What we pay now",
                "",
                "- June to September: between EUR 84 and EUR 97 a month",
                "- October: EUR 118.60, as the heating came on",
                "- Expect EUR 140 or more a month from November to February",
                "",
                "## Options",
                "",
                "| Contract | Electricity per kWh | Gas per m3 | Fixed costs |",
                "| --- | --- | --- | --- |",
                "| Variable (current) | EUR 0.31 | EUR 1.42 | EUR 18.50 |",
                "| Fixed, 1 year | EUR 0.29 | EUR 1.38 | EUR 21.00 |",
                "| Fixed, 3 years | EUR 0.30 | EUR 1.35 | EUR 21.00 |",
                "",
                "## Decision",
                "",
                "Stay variable for now and look again in March. The higher fixed costs eat "
                "most of the saving, and we want to see the effect of the new radiator "
                "foil first. Sam to check the meter readings on the first of each month.",
            )
        ),
    ),
    DemoNote(
        key="note-washer-purchase",
        title="New washing machine",
        document_date=date(2025, 11, 16),
        language=DocumentLanguage.ENG,
        summary="Sam's notes on choosing and installing the Demo Wash 800, and where its "
        "warranty and manual are filed.",
        tags=("appliances", "home"),
        body="\n".join(
            (
                "# New washing machine",
                "",
                "The old machine stopped spinning, so we bought a Demo Wash 800 from "
                "Example Appliances.",
                "",
                "## Why this one",
                "",
                "- 8 kg drum: enough for the three of us",
                "- energy label A, and a quick 30-minute programme",
                "- 10 years on the motor",
                "",
                "## Installation",
                "",
                "Installed in the utility room on the Sunday after delivery. Remember to "
                "take out the transport bolts first: they are in the drawer under the sink "
                "now, in case we ever move.",
                "",
                "## Paperwork",
                "",
                "The warranty certificate and the manual excerpt are both in the archive, "
                "tagged appliances. The warranty runs for two years from the purchase date.",
            )
        ),
    ),
)

#: The saved Spending questions.
CHARTS: tuple[DemoChart, ...] = (
    DemoChart(
        name="Household spending by category",
        question_text="What does the Example household spend each month, by category?",
        rule=Rule().model_dump(),
        default_grain=Grain.MONTH,
        default_split="category",
    ),
    DemoChart(
        name="Energy and water",
        question_text="What do energy and water cost us each month?",
        rule=Rule(all=[Clause(facet="category", values=["energy", "water"])]).model_dump(),
        default_grain=Grain.MONTH,
        default_split="sender",
    ),
)
