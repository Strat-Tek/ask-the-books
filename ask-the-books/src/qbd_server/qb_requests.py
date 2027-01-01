from __future__ import annotations

import re
from xml.sax.saxutils import escape

from . import QBXML_VERSION

ALLOWED_REQUESTS = frozenset(
    {
        "CompanyQueryRq",
        "AgingReportQueryRq",
        "GeneralSummaryReportQueryRq",
        "GeneralDetailReportQueryRq",
        "JobReportQueryRq",
        "CustomerQueryRq",
        "VendorQueryRq",
        "ItemQueryRq",
        "ItemInventoryQueryRq",
        "EmployeeQueryRq",
        "AccountQueryRq",
        "ClassQueryRq",
        "StandardTermsQueryRq",
        "InvoiceQueryRq",
        "SalesReceiptQueryRq",
        "CreditMemoQueryRq",
        "EstimateQueryRq",
        "SalesOrderQueryRq",
        "BillQueryRq",
        "VendorCreditQueryRq",
        "ReceivePaymentQueryRq",
        "DepositQueryRq",
        "PurchaseOrderQueryRq",
    }
)


ITERATOR_REQUESTS = frozenset(
    {
        "CustomerQueryRq",
        "VendorQueryRq",
        "InvoiceQueryRq",
        "SalesReceiptQueryRq",
        "CreditMemoQueryRq",
        "EstimateQueryRq",
        "SalesOrderQueryRq",
        "VendorCreditQueryRq",
        "ItemInventoryQueryRq",
        "ReceivePaymentQueryRq",
        "BillQueryRq",
        "PurchaseOrderQueryRq",
        "ItemQueryRq",
    }
)


def iterate(xml: str, mode: str, iterator_id: str = "") -> str:
    names = request_names(xml)
    if len(names) != 1:
        raise ValueError("iterate needs exactly one request in the message, found %d" % len(names))
    name = names[0]
    if name not in ITERATOR_REQUESTS:
        raise ValueError("%s does not take the iterator" % name)
    if mode == "Start":
        attrs = ' iterator="Start"'
    elif mode == "Continue":
        if not iterator_id:
            raise ValueError("a Continue needs the iteratorID of the reply before it")
        attrs = ' iterator="Continue" iteratorID="%s"' % escape(iterator_id, {'"': "&quot;"})
    else:
        raise ValueError("unknown iterator mode %r" % (mode,))
    m = re.compile(r"<%s(?=[\s/>])([^>]*)>" % re.escape(name)).search(xml, max(0, xml.find("<QBXMLMsgsRq")))
    if m is None:
        raise ValueError("opening tag of %s not found" % name)
    if re.search(r"(?:^|\s)iterator(?:ID)?\s*=", m.group(1)):
        raise ValueError("%s already carries an iterator attribute" % name)
    at = m.start() + 1 + len(name)
    return xml[:at] + attrs + xml[at:]


def _ascii_xml(text: str) -> str:
    return text.encode("ascii", "xmlcharrefreplace").decode("ascii")


def envelope(inner: str, version: str = QBXML_VERSION) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<?qbxml version="%s"?>\n'
        '<QBXML><QBXMLMsgsRq onError="stopOnError">%s</QBXMLMsgsRq></QBXML>' % (version, _ascii_xml(inner))
    )


def company_query() -> str:
    return envelope('<CompanyQueryRq requestID="1"/>')


def request_names(xml: str) -> list[str]:
    import xml.etree.ElementTree as ET

    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)", xml, re.IGNORECASE):
        from .qb_errors import QbError

        raise QbError("E8_NOT_SENT", raw="request holds a DOCTYPE or ENTITY declaration")
    body = xml.split("?>", 2)[-1] if xml.lstrip().startswith("<?") else xml
    root = ET.fromstring(body)
    msgs = root.find("QBXMLMsgsRq")
    if msgs is None:
        return []
    return [child.tag for child in msgs]
