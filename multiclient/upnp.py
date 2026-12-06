"""Pure-Python UPnP IGD (Internet Gateway Device) automatic port-mapping helper.

Zero third-party dependencies. Uses SSDP UDP multicast discovery + HTTP SOAP calls to politely
request a temporary TCP port forward on the user's home router when hosting starts, and remove
the mapping cleanly when hosting stops.
"""
import re
import socket
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Optional, Tuple


SSDP_ADDR = ("239.255.255.250", 1900)
WAN_SERVICES = (
    "urn:schemas-upnp-org:service:WANIPConnection:2",
    "urn:schemas-upnp-org:service:WANIPConnection:1",
    "urn:schemas-upnp-org:service:WANPPPConnection:1",
)


@dataclass
class UPnPMapping:
    control_url: str
    service_type: str
    external_ip: str
    external_port: int
    internal_ip: str
    internal_port: int


def _ssdp_discover(timeout: float = 2.0) -> Optional[str]:
    """Send an SSDP M-SEARCH broadcast and return the first IGD XML description URL found."""
    targets = (
        "urn:schemas-upnp-org:device:InternetGatewayDevice:1",
        "urn:schemas-upnp-org:device:InternetGatewayDevice:2",
        "urn:schemas-upnp-org:service:WANIPConnection:1",
    )
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.settimeout(timeout)
    try:
        for st in targets:
            msg = (
                "M-SEARCH * HTTP/1.1\r\n"
                "HOST: 239.255.255.250:1900\r\n"
                'MAN: "ssdp:discover"\r\n'
                "MX: 1\r\n"
                f"ST: {st}\r\n\r\n"
            ).encode("ascii")
            try:
                sock.sendto(msg, SSDP_ADDR)
            except OSError:
                continue
        while True:
            try:
                data, _addr = sock.recvfrom(4096)
            except socket.timeout:
                break
            except OSError:
                break
            text = data.decode("iso-8859-1", errors="replace")
            m = re.search(r"(?im)^location:\s*(\S+)", text)
            if m:
                return m.group(1).strip()
    finally:
        sock.close()
    return None


def _parse_control_url(desc_url: str, xml_bytes: bytes) -> Optional[Tuple[str, str]]:
    """Parse an IGD XML description and return (control_url, service_type) for WANIP/WANPPP."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    for elem in root.iter():
        if not elem.tag.endswith("service"):
            continue
        stype = ""
        curl = ""
        for ch in elem:
            if ch.tag.endswith("serviceType") and ch.text:
                stype = ch.text.strip()
            elif ch.tag.endswith("controlURL") and ch.text:
                curl = ch.text.strip()
        if stype in WAN_SERVICES and curl:
            full_url = urllib.parse.urljoin(desc_url, curl)
            return full_url, stype
    return None


def _soap_call(control_url: str, service_type: str, action: str, body_xml: str, timeout: float = 3.0) -> bytes:
    envelope = (
        '<?xml version="1.0"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        "<s:Body>"
        f'<u:{action} xmlns:u="{service_type}">{body_xml}</u:{action}>'
        "</s:Body></s:Envelope>"
    ).encode("utf-8")
    req = urllib.request.Request(
        control_url,
        data=envelope,
        headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": f'"{service_type}#{action}"',
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def open_upnp_port(internal_ip: str, port: int, description: str = "InfinityGrid Tabletop", timeout: float = 2.0) -> Tuple[Optional[UPnPMapping], str]:
    """Attempt to open TCP `port` on the local UPnP router.

    Returns `(UPnPMapping, "")` on success, or `(None, human_readable_reason)` on failure.
    """
    desc_url = _ssdp_discover(timeout=timeout)
    if not desc_url:
        return None, "No UPnP-enabled router responded on this network (UPnP may be disabled or behind CGNAT)."

    try:
        with urllib.request.urlopen(desc_url, timeout=3.0) as resp:
            xml_bytes = resp.read()
    except Exception as ex:
        return None, f"Could not read router UPnP description: {ex}"

    found = _parse_control_url(desc_url, xml_bytes)
    if not found:
        return None, "Router UPnP gateway did not advertise a WANIPConnection service."
    control_url, service_type = found

    # 1. Request external IP address
    ext_ip = ""
    try:
        ip_xml = _soap_call(control_url, service_type, "GetExternalIPAddress", "")
        m = re.search(rb"<NewExternalIPAddress>([^<]+)</NewExternalIPAddress>", ip_xml)
        if m:
            ext_ip = m.group(1).decode("ascii", errors="ignore").strip()
    except Exception as ex:
        return None, f"Could not query external IP from router: {ex}"

    if not ext_ip or ext_ip.startswith(("10.", "192.168.", "100.64.", "0.")):
        return None, f"Router reported a private/CGNAT WAN IP ({ext_ip or 'empty'}) — use Online Relay Server instead."

    # 2. Add temporary TCP port mapping (lease = 3600s)
    args = (
        "<NewRemoteHost></NewRemoteHost>"
        f"<NewExternalPort>{int(port)}</NewExternalPort>"
        "<NewProtocol>TCP</NewProtocol>"
        f"<NewInternalPort>{int(port)}</NewInternalPort>"
        f"<NewInternalClient>{internal_ip}</NewInternalClient>"
        "<NewEnabled>1</NewEnabled>"
        f"<NewPortMappingDescription>{description}</NewPortMappingDescription>"
        "<NewLeaseDuration>3600</NewLeaseDuration>"
    )
    try:
        _soap_call(control_url, service_type, "AddPortMapping", args)
    except Exception as ex:
        return None, f"Router rejected UPnP port mapping for TCP {port}: {ex}"

    return UPnPMapping(
        control_url=control_url,
        service_type=service_type,
        external_ip=ext_ip,
        external_port=int(port),
        internal_ip=internal_ip,
        internal_port=int(port),
    ), ""


def close_upnp_port(mapping: Optional[UPnPMapping]) -> bool:
    """Best-effort removal of a previously created UPnP TCP port mapping."""
    if mapping is None:
        return True
    args = (
        "<NewRemoteHost></NewRemoteHost>"
        f"<NewExternalPort>{int(mapping.external_port)}</NewExternalPort>"
        "<NewProtocol>TCP</NewProtocol>"
    )
    try:
        _soap_call(mapping.control_url, mapping.service_type, "DeletePortMapping", args, timeout=2.0)
        return True
    except Exception:
        return False
