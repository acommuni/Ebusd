# -*- coding: utf-8 -*-
"""Central registry and decoders for the john30 ebusd built-in data types.

The registry mirrors DataTypeList/NumberDataType/DataType in john30/ebusd.
It is deliberately pure stdlib and independent from SQLite, CSV files and the
bus, so the conversion tool is read-only and can be tested with official
vectors from src/lib/ebus/test/test_data.cpp.

Two display conventions are available:
- ``john30``: replacement values become ``-`` and invalid values are errors;
- ``project``: historical viewer behavior, notably raw numeric replacement
  values and permissive BCD nibbles. Positional CSV decoding uses this mode.

References:
https://github.com/john30/ebusd/wiki/4.3.-Builtin-data-types
https://github.com/john30/ebusd/blob/master/src/lib/ebus/datatype.cpp
https://github.com/john30/ebusd/blob/master/src/lib/ebus/test/test_data.cpp
"""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
import math
import re
import struct


@dataclass(frozen=True)
class DataTypeSpec:
    """Declarative equivalent of a john30 DataTypeList entry."""

    id: str
    family: str
    description: str
    size: object = 1                 # bytes, or None for the remaining input
    signed: bool = False
    reverse: bool = False
    divisor: int = 1
    replacement: object = None
    required: bool = False
    min_raw: object = None
    max_raw: object = None
    encoding: object = None
    first_bit: int = 0
    bit_count: int = 8
    max_bits: object = None
    resolution: int = 0
    adjustable: bool = False
    precision: object = None


_SPECS = {}
_CATALOG = []


def _add(spec, catalog=True):
    _SPECS[spec.id.upper()] = spec
    if catalog:
        _CATALOG.append(spec)
    return spec


def _number(identifier, size, description, **kwargs):
    signed = kwargs.pop("signed", False)
    required = kwargs.pop("required", False)
    bits = size * 8
    full = 1 << bits
    sign = 1 << (bits - 1)
    kwargs.setdefault("replacement", None if required else (sign if signed else full - 1))
    if signed:
        kwargs.setdefault("min_raw", sign if required else sign + 1)
        kwargs.setdefault("max_raw", sign - 1)
    else:
        kwargs.setdefault("min_raw", 0)
        kwargs.setdefault("max_raw", full - 1 if required else full - 2)
    return _add(DataTypeSpec(identifier, "number", description, size=size,
                             signed=signed, required=required, **kwargs))


def _string(identifier, description, encoding):
    return _add(DataTypeSpec(identifier, "string", description, size=1,
                             encoding=encoding, adjustable=True,
                             replacement=0 if encoding != "STR" else 0x20))


def _datetime(identifier, size, description, encoding, **kwargs):
    return _add(DataTypeSpec(identifier, "datetime", description, size=size,
                             encoding=encoding, **kwargs))


# Strings and ignored data. Adjustable lengths accept :1..:31 and :*.
_string("STR", "Chaîne de caractères, remplissage par espaces", "STR")
_string("NTS", "Chaîne terminée par 0x00", "NTS")
_string("HEX", "Octets hexadécimaux séparés par des espaces", "HEX")
_add(DataTypeSpec("IGN", "ignore", "Octets ignorés, aucune valeur", size=1,
                  encoding="IGN", adjustable=True, replacement=0))

# Dates and times from the john30 builtin table.
_datetime("BDA", 4, "Date BCD avec jour de semaine (dimanche=7)", "BDA",
          replacement=0xff)
_datetime("BDA:3", 3, "Date BCD sans jour de semaine", "BDA", replacement=0xff)
_datetime("BDZ", 4, "Date BCD avec jour de semaine (dimanche=6)", "BDZ",
          replacement=0xff)
_datetime("HDA", 4, "Date hexadécimale avec jour de semaine (dimanche=7)", "HDA",
          replacement=0xff)
_datetime("HDA:3", 3, "Date hexadécimale sans jour de semaine", "HDA",
          replacement=0xff)
_datetime("DAY", 2, "Jours écoulés depuis le 01.01.1900", "DAY", replacement=0xffff)
_datetime("DTM", 4, "Minutes écoulées depuis le 01.01.2009 00:00", "DTM", required=True)
_datetime("BTI", 3, "Heure BCD secondes, minutes, heures", "BTI",
          reverse=True, replacement=0xff)
_datetime("HTI", 3, "Heure hexadécimale heures, minutes, secondes", "HTI",
          replacement=0xff)
_datetime("VTI", 3, "Heure Vaillant secondes, minutes, heures", "VTI",
          reverse=True, replacement=0x63)
_datetime("BTM", 2, "Heure BCD minutes, heures", "BTM",
          reverse=True, replacement=0xff)
_datetime("HTM", 2, "Heure hexadécimale heures, minutes", "HTM", replacement=0xff)
_datetime("VTM", 2, "Heure Vaillant minutes, heures", "VTM",
          reverse=True, replacement=0xff)
_datetime("MIN", 2, "Minutes écoulées depuis minuit", "MIN", replacement=0xffff)
_datetime("TTM", 1, "Heure tronquée, pas de 10 minutes", "TTM",
          replacement=0x90, resolution=10)
_datetime("TTH", 1, "Heure tronquée sur 6 bits, pas de 30 minutes", "TTH",
          replacement=0, bit_count=6, resolution=30)
_datetime("TTQ", 1, "Heure tronquée sur 7 bits, pas de 15 minutes", "TTQ",
          replacement=0, bit_count=7, resolution=15)

# BCD/HCD and weekdays.
_number("PIN", 2, "BCD non signé big-endian, 0000 à 9999",
        reverse=True, encoding="BCD", replacement=0xffff, max_raw=9999)
for _n in (1, 2, 3, 4):
    _number("BCD" if _n == 1 else "BCD:%d" % _n, _n,
            "BCD non signé little-endian sur %d octet%s" % (_n, "s" if _n > 1 else ""),
            encoding="BCD", max_raw=100 ** _n - 1)
_add(DataTypeSpec("BCD:1", "number", "BCD non signé sur 1 octet", size=1,
                  encoding="BCD", replacement=0xff, min_raw=0, max_raw=99))
_number("HCD", 4, "HCD non signé little-endian sur 4 octets",
        encoding="HCD", required=True, max_raw=99999999)
for _n in (1, 2, 3, 4):
    _number("HCD:%d" % _n, _n, "HCD non signé little-endian sur %d octet%s" %
            (_n, "s" if _n > 1 else ""), encoding="HCD", required=True,
            max_raw=100 ** _n - 1)
_number("BDY", 1, "Jour de semaine, lundi=0 à dimanche=6", encoding="BDY",
        replacement=0x07, min_raw=0, max_raw=6)
_number("HDY", 1, "Jour de semaine, lundi=1 à dimanche=7", encoding="HDY",
        replacement=0x00, min_raw=1, max_raw=7)

# One-byte numbers.
_number("UCH", 1, "Entier non signé, 0 à 254")
_number("U1L", 1, "Entier non signé sans valeur de remplacement, 0 à 255", required=True)
_number("SCH", 1, "Entier signé, -127 à 127", signed=True)
_number("S1L", 1, "Entier signé sans remplacement, -128 à 127", signed=True, required=True)
_number("D1B", 1, "Entier signé, -127 à 127", signed=True)
_number("D1C", 1, "Nombre non signé divisé par 2", divisor=2, max_raw=0xc8)

# Two-byte numbers, fixed-point and IEEE754.
_number("D2B", 2, "Nombre signé little-endian divisé par 256", signed=True, divisor=256)
_number("D2C", 2, "Nombre signé little-endian divisé par 16", signed=True, divisor=16)
_number("FLT", 2, "Nombre signé little-endian divisé par 1000", signed=True, divisor=1000)
_number("FLR", 2, "Nombre signé big-endian divisé par 1000", signed=True,
        reverse=True, divisor=1000)
_number("UIN", 2, "Entier non signé little-endian, 0 à 65534")
_number("UIR", 2, "Entier non signé big-endian, 0 à 65534", reverse=True)
_number("U2L", 2, "Entier non signé little-endian sans remplacement", required=True)
_number("U2B", 2, "Entier non signé big-endian sans remplacement", reverse=True, required=True)
_number("SIN", 2, "Entier signé little-endian, -32767 à 32767", signed=True)
_number("SIR", 2, "Entier signé big-endian, -32767 à 32767", signed=True, reverse=True)
_number("S2L", 2, "Entier signé little-endian sans remplacement", signed=True, required=True)
_number("S2B", 2, "Entier signé big-endian sans remplacement", signed=True,
        reverse=True, required=True)

# Three-byte numbers.
_number("U3N", 3, "Entier non signé little-endian sur 3 octets")
_number("U3R", 3, "Entier non signé big-endian sur 3 octets", reverse=True)
_number("U3L", 3, "Entier non signé little-endian sur 3 octets sans remplacement", required=True)
_number("U3B", 3, "Entier non signé big-endian sur 3 octets sans remplacement",
        reverse=True, required=True)
_number("S3N", 3, "Entier signé little-endian sur 3 octets", signed=True)
_number("S3R", 3, "Entier signé big-endian sur 3 octets", signed=True, reverse=True)
_number("S3L", 3, "Entier signé little-endian sur 3 octets sans remplacement",
        signed=True, required=True)
_number("S3B", 3, "Entier signé big-endian sur 3 octets sans remplacement",
        signed=True, reverse=True, required=True)

# Four-byte integers and IEEE754 binary32.
_number("ULG", 4, "Entier non signé little-endian sur 4 octets")
_number("ULR", 4, "Entier non signé big-endian sur 4 octets", reverse=True)
_number("U4L", 4, "Entier non signé little-endian sans remplacement", required=True)
_number("U4B", 4, "Entier non signé big-endian sans remplacement", reverse=True, required=True)
_number("SLG", 4, "Entier signé little-endian sur 4 octets", signed=True)
_number("SLR", 4, "Entier signé big-endian sur 4 octets", signed=True, reverse=True)
_number("S4L", 4, "Entier signé little-endian sans remplacement", signed=True, required=True)
_number("S4B", 4, "Entier signé big-endian sans remplacement", signed=True,
        reverse=True, required=True)
_number("EXP", 4, "Float IEEE754 binary32 little-endian", signed=True,
        encoding="EXP", replacement=0x7fc00000, min_raw=0xfeffffff, max_raw=0x7effffff)
_number("EXR", 4, "Float IEEE754 binary32 big-endian", signed=True, reverse=True,
        encoding="EXP", replacement=0x7fc00000, min_raw=0xfeffffff, max_raw=0x7effffff)

# Bit fields. The suffix is a bit count, not a byte count.
for _bit in range(8):
    _add(DataTypeSpec("BI%d" % _bit, "bits", "Champ de bits à partir du bit %d" % _bit,
                      size=1, first_bit=_bit, bit_count=1,
                      max_bits=7 if _bit <= 1 else 8 - _bit,
                      required=True, adjustable=_bit < 7))
_add(DataTypeSpec("BI3:2", "bits", "Deux bits à partir du bit 3", size=1,
                  first_bit=3, bit_count=2, required=True))


def resolve_type(identifier, length=None):
    """Resolve ``UIN``, ``BCD:2``, ``HEX:*`` or a bit count to a spec."""
    base = str(identifier or "").strip().upper()
    if not base:
        return None
    if length is not None:
        key = base + ":" + str(length).upper()
        if key in _SPECS:
            return _SPECS[key]
    spec = _SPECS.get(base)
    if spec is None or length is None:
        return spec
    if isinstance(length, str) and length.upper() == "*":
        if not spec.adjustable:
            return None
        return replace(spec, id=base + ":*", size=None)
    try:
        value = int(length)
    except (TypeError, ValueError):
        return None
    if spec.family == "bits":
        if not 1 <= value <= (spec.max_bits or spec.bit_count):
            return None
        return replace(spec, id=base + ":" + str(value), bit_count=value)
    if not spec.adjustable or not 1 <= value <= 31:
        return None
    return replace(spec, id=base + ":" + str(value), size=value)


def parse_type(identifier):
    """Parse a type suffix, returning ``(base, length)``; length may be ``*``."""
    match = re.fullmatch(r"([A-Z][A-Z0-9]*)(?::(\d+|\*))?",
                         str(identifier or "").strip().upper())
    if not match:
        return None, None
    return match.group(1), match.group(2)


def _result(spec, offset, size, value=None, display="", raw_value=None, error=""):
    return {"type": spec.id, "family": spec.family, "description": spec.description,
            "offset": offset, "size": size, "value": value, "display": display,
            "raw_value": raw_value, "error": error}


def _error(spec, offset, size, message):
    return _result(spec, offset, size, error=message)


def _invalid(spec, offset, size, strict, message="Valeur invalide ou absente"):
    # Project positional decoding historically represented invalid text/date
    # values as None. Keep that behavior while exposing the reason to the tool.
    return _error(spec, offset, size, message if strict else "Valeur invalide ou absente")


def _precision(spec):
    if spec.precision is not None:
        return spec.precision
    precision = 0
    divisor = abs(spec.divisor)
    exp = 1
    while exp < divisor and exp < 1000000000:
        exp *= 10
        precision += 1
    return precision


def _format_number(spec, value):
    if spec.id == "PIN":
        return str(int(value)).zfill(spec.size * 2)
    if spec.encoding == "EXP":
        return "0.0" if value == 0 else format(value, ".6g")
    if spec.divisor > 1:
        return ("%.*f" % (_precision(spec), value))
    if spec.divisor < -1:
        return ("%.*f" % (_precision(spec), value))
    return str(int(value)) if float(value).is_integer() else format(value, ".15g")


def _signed_range_ok(raw, spec):
    bits = spec.size * 8
    sign = 1 << (bits - 1)
    negative = bool(raw & sign)
    minimum, maximum = spec.min_raw, spec.max_raw
    if minimum & sign:
        if negative and raw < minimum:
            return False
    elif negative or raw < minimum:
        return False
    if maximum & sign:
        if not negative or raw > maximum:
            return False
    elif not negative and raw > maximum:
        return False
    return True


def _float32(raw):
    return struct.unpack("<f", struct.pack("<I", raw & 0xffffffff))[0]


def _decode_number(spec, chunk, offset, strict):
    size = len(chunk)
    encoding = spec.encoding
    if encoding == "EXP":
        raw = int.from_bytes(chunk, "big" if spec.reverse else "little")
        value = _float32(raw)
        if not strict:
            if not math.isfinite(value):
                return _invalid(spec, offset, size, False, "Float IEEE754 non fini")
            return _result(spec, offset, size, value, _format_number(spec, value), raw)
        if raw == spec.replacement:
            return _result(spec, offset, size, "-", "-", raw)
        if not math.isfinite(value):
            return _result(spec, offset, size, "-", "-", raw)
        minimum, maximum = _float32(spec.min_raw), _float32(spec.max_raw)
        if value < minimum or value > maximum:
            return _error(spec, offset, size, "Float IEEE754 hors plage john30")
        return _result(spec, offset, size, value, _format_number(spec, value), raw)

    if encoding in ("BCD", "HCD"):
        if strict and encoding == "BCD" and not spec.required and any(b == 0xff for b in chunk):
            return _result(spec, offset, size, "-", "-", spec.replacement)
        sequence = chunk if spec.reverse else reversed(chunk)
        raw = 0
        for byte in sequence:
            if strict and encoding == "BCD" and ((byte >> 4) > 9 or (byte & 15) > 9):
                return _error(spec, offset, size, "Nibble BCD invalide dans %02x" % byte)
            if strict and encoding == "HCD" and byte > 0x63:
                return _error(spec, offset, size, "Octet HCD invalide dans %02x" % byte)
            digit = byte if encoding == "HCD" else (byte >> 4) * 10 + (byte & 15)
            raw = raw * 100 + digit
    else:
        raw = int.from_bytes(chunk, "big" if spec.reverse else "little")

    if strict and not spec.required and raw == spec.replacement:
        return _result(spec, offset, size, "-", "-", raw)
    if strict:
        range_ok = _signed_range_ok(raw, spec) if spec.signed else (
            spec.min_raw <= raw <= spec.max_raw)
        if not range_ok:
            return _error(spec, offset, size, "Valeur brute %d hors plage john30" % raw)

    negative = spec.signed and bool(raw & (1 << (size * 8 - 1)))
    numeric = raw - (1 << (size * 8)) if negative else raw
    if spec.divisor > 1:
        numeric = numeric / spec.divisor
    elif spec.divisor < 0:
        numeric = numeric * (-spec.divisor)

    if strict and encoding in ("BDY", "HDY"):
        names = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
        index = raw if encoding == "BDY" else raw - 1
        return _result(spec, offset, size, names[index], names[index], raw)
    display = _format_number(spec, numeric)
    return _result(spec, offset, size, numeric, display, raw)


def _decode_bcd_byte(byte, strict):
    if strict and ((byte >> 4) > 9 or (byte & 15) > 9):
        raise ValueError("Nibble BCD invalide dans %02x" % byte)
    return (byte >> 4) * 10 + (byte & 15)


def _date_value(spec, chunk, offset, strict):
    encoding = spec.encoding
    size = len(chunk)
    if encoding in ("BDA", "BDZ", "HDA"):
        indices = (0, 1, 3) if size == 4 else (0, 1, 2)
        if any(chunk[i] in (0, 0xff) for i in indices):
            return (_result(spec, offset, size, "-.-.-", "-.-.-") if strict
                    else _invalid(spec, offset, size, False))
        try:
            values = [_decode_bcd_byte(chunk[i], strict) if encoding in ("BDA", "BDZ")
                      else chunk[i] for i in indices]
        except ValueError as exc:
            return _error(spec, offset, size, str(exc))
        day, month, year = values[0], values[1], 2000 + values[2]
        if not (1 <= day <= 31 and 1 <= month <= 12):
            return _invalid(spec, offset, size, strict, "Date invalide")
        display = "%02d.%02d.%04d" % (day, month, year)
        return _result(spec, offset, size, display, display)
    if encoding == "DAY":
        raw = int.from_bytes(chunk, "little")
        if raw == 0xffff:
            return (_result(spec, offset, size, "-.-.-", "-.-.-", raw) if strict
                    else _invalid(spec, offset, size, False))
        if strict and raw == 0:
            return _error(spec, offset, size, "Date DAY invalide")
        try:
            value = datetime(1900, 1, 1) + timedelta(days=raw)
        except OverflowError:
            return _invalid(spec, offset, size, strict, "Date DAY hors plage")
        display = value.strftime("%d.%m.%Y")
        return _result(spec, offset, size, display, display, raw)
    if encoding == "DTM":
        raw = int.from_bytes(chunk, "little")
        try:
            value = datetime(2009, 1, 1) + timedelta(minutes=raw)
        except OverflowError:
            return _invalid(spec, offset, size, strict, "Date DTM hors plage")
        display = value.strftime("%d.%m.%Y %H:%M")
        return _result(spec, offset, size, display, display, raw)
    return None


def _time_value(spec, chunk, offset, strict):
    encoding = spec.encoding
    size = len(chunk)
    if encoding in ("BDA", "BDZ", "HDA", "DAY", "DTM"):
        return _date_value(spec, chunk, offset, strict)
    if encoding == "MIN":
        raw = int.from_bytes(chunk, "little")
        if raw == 0xffff:
            return (_result(spec, offset, size, "-:-", "-:-", raw) if strict
                    else _invalid(spec, offset, size, False))
        if raw > 1440:
            return _invalid(spec, offset, size, strict, "MIN supérieur à 24:00")
        display = "%02d:%02d" % divmod(raw, 60)
        return _result(spec, offset, size, display, display, raw)
    if encoding in ("TTM", "TTH", "TTQ"):
        symbol = chunk[0]
        if symbol == spec.replacement:
            return (_result(spec, offset, size, "-:-", "-:-", symbol) if strict
                    else _invalid(spec, offset, size, False))
        raw = symbol & ((1 << spec.bit_count) - 1)
        units = 60 // spec.resolution
        hour, minute = divmod(raw, units)
        minute *= spec.resolution
        if hour > 24 or (hour == 24 and minute):
            return _invalid(spec, offset, size, strict, "Heure tronquée invalide")
        display = "%02d:%02d" % (hour, minute)
        return _result(spec, offset, size, display, display, raw)

    bcd = encoding in ("BTI", "BTM")
    if any(byte == spec.replacement or (not strict and byte == 0xff) for byte in chunk):
        missing = "-:-:-" if size == 3 else "-:-"
        return (_result(spec, offset, size, missing, missing) if strict
                else _invalid(spec, offset, size, False))
    try:
        values = [_decode_bcd_byte(byte, strict) if bcd else byte for byte in chunk]
    except ValueError as exc:
        return _error(spec, offset, size, str(exc))
    if encoding in ("BTI", "VTI"):
        second, minute, hour = values
    elif encoding in ("BTM", "VTM"):
        minute, hour = values
        second = None
    else:
        hour, minute = values[:2]
        second = values[2] if size == 3 else None
    if hour > 24 or minute > 59 or (second is not None and second > 59) or (
            hour == 24 and (minute or second)):
        return _invalid(spec, offset, size, strict, "Heure invalide")
    display = "%02d:%02d" % (hour, minute)
    if second is not None:
        display += ":%02d" % second
    return _result(spec, offset, size, display, display)


def decode_spec(spec, payload, offset=0, convention="john30"):
    """Decode one spec from a payload byte sequence at a byte offset."""
    strict = convention == "john30"
    if convention not in ("john30", "project"):
        raise ValueError("Convention inconnue : " + str(convention))
    try:
        offset = int(offset)
    except (TypeError, ValueError):
        raise ValueError("Offset invalide")
    if offset < 0:
        raise ValueError("L'offset doit être positif ou nul")
    size = len(payload) - offset if spec.size is None else spec.size
    if size is None or size < 1 or offset + size > len(payload):
        available = max(0, len(payload) - offset)
        needed = "le reste" if spec.size is None else str(spec.size)
        return _error(spec, offset, size or 0,
                      "Pas assez d'octets : %s requis, %d disponible(s)" % (needed, available))
    chunk = bytes(payload[offset:offset + size])
    if spec.family == "ignore":
        return _result(spec, offset, size, "", "")
    if spec.family == "string":
        if spec.encoding == "HEX":
            display = " ".join("%02x" % byte for byte in chunk)
            return _result(spec, offset, size, display, display)
        chars = []
        for byte in chunk:
            if byte == 0:
                break
            if byte < 0x20:
                chars.append(" " if spec.encoding == "STR" else "?")
            elif 0x20 <= byte <= 0x7e:
                chars.append(chr(byte))
            else:
                chars.append("?")
        display = "".join(chars)
        return _result(spec, offset, size, display, display)
    if spec.family == "bits":
        if spec.first_bit + spec.bit_count > 8:
            return _error(spec, offset, size, "Champ de bits au-delà du bit 7")
        raw = (chunk[0] >> spec.first_bit) & ((1 << spec.bit_count) - 1)
        return _result(spec, offset, size, raw, str(raw), raw)
    if spec.family == "number":
        return _decode_number(spec, chunk, offset, strict)
    if spec.family == "datetime":
        return _time_value(spec, chunk, offset, strict)
    return _error(spec, offset, size, "Famille de type inconnue")


def decode_type(identifier, payload, offset=0, convention="john30"):
    """Decode a type identifier such as ``UIN``, ``BCD:2`` or ``HEX:*``."""
    base, length = parse_type(identifier)
    spec = resolve_type(base, length)
    if spec is None:
        raise ValueError("Type ebusd inconnu ou longueur invalide : " + str(identifier))
    return decode_spec(spec, payload, offset, convention)


def parse_hex_input(text, mode="auto"):
    """Return ``(payload, nn)`` from NN+payload or raw payload hexadecimal."""
    cleaned = re.sub(r"[\s_]", "", str(text or "")).lower()
    if cleaned.startswith("0x"):
        cleaned = cleaned[2:]
    if not cleaned or not re.fullmatch(r"[0-9a-f]+", cleaned) or len(cleaned) % 2:
        raise ValueError("Saisir des octets hexadécimaux complets, par exemple 03013403 (X est seulement un repère à remplacer).")
    if len(cleaned) > 256:
        raise ValueError("Entrée limitée à 128 octets")
    raw = bytes.fromhex(cleaned)
    if mode == "payload":
        return raw, None
    if mode != "auto":
        raise ValueError("Mode inconnu : " + str(mode))
    if len(raw) < 2:
        raise ValueError("Le mode Auto attend NN suivi du payload")
    nn = raw[0]
    if len(raw) != nn + 1:
        raise ValueError("NN=%d attend %d octets de payload, %d reçu(s)" %
                         (nn, nn, len(raw) - 1))
    if nn < 1:
        raise ValueError("Le payload est vide")
    return raw[1:], nn


# Exact positive read vectors from john30 test_data.cpp. The leading telegram
# header is removed; the project convention NN+payload is retained.
OFFICIAL_EXAMPLES = {
    "STR:10": "0a48616c6c6f2c20447521", "STR:*": "056162636465",
    "NTS:10": "0a48616c6c6f2c20447521", "NTS:*": "06616263646500",
    "HEX": "0120", "HEX:10": "0a48616c6c6f2c20447521", "HEX:*": "0548616c6c6f",
    "IGN:10": "0a00000000000000000000",
    "BDA": "0426100714", "BDA:3": "03261014", "BDZ": "0426100614",
    "HDA": "041a0a070e", "HDA:3": "031a0a0e", "DAY": "02d0a3",
    "DTM": "0473128000", "BTI": "03580421", "HTI": "0315043a",
    "VTI": "033a0415", "BTM": "020421", "HTM": "021504", "VTM": "020415",
    "MIN": "02f004", "TTM": "0188", "TTH": "012d", "TTQ": "015a",
    "BDY": "0100", "HDY": "0101", "PIN": "021234",
    "BCD": "0126", "BCD:1": "0126", "BCD:2": "022601",
    "BCD:3": "03462301", "BCD:4": "0467452301",
    "HCD": "04432d1701", "HCD:1": "011a", "HCD:2": "021a01",
    "HCD:3": "032e1701", "HCD:4": "04432d1701",
    "UCH": "0126", "U1L": "01ff", "SCH": "01a6", "S1L": "0180",
    "D1B": "01a6", "D1C": "0127", "D2B": "020112", "D2C": "020112",
    "FLT": "02a6ff", "FLR": "02ffa6", "EXP": "04ec51b8bd", "EXR": "04bdb851ec",
    "UIN": "022600", "UIR": "020026", "SIN": "02a6ff", "SIR": "02ffa6",
    "S2L": "02a6ff", "S2B": "02ffa6",
    "U3N": "03260000", "U3R": "03000026", "S3N": "03a6ffff", "S3R": "03ffffa6",
    "ULG": "0426000000", "ULR": "0400000026", "SLG": "04a6ffffff", "SLR": "04ffffffa6",
    "BI3": "0108", "BI3:2": "0118",
}

# Variants without their own positive vector reuse an official raw vector.
# The expected value is computed with the variant itself and marked adapted.
EXAMPLE_SOURCE = {
    "STR": "STR:10", "NTS": "NTS:10", "IGN": "IGN:10", "IGN:*": "IGN:10",
    "U2L": "UIN", "U2B": "UIR", "U3L": "U3N", "U3B": "U3R",
    "S3L": "S3N", "S3B": "S3R", "U4L": "ULG", "U4B": "ULR",
    "S4L": "SLG", "S4B": "SLR",
    "BI0": "BI3", "BI1": "BI3", "BI2": "BI3", "BI4": "BI3",
    "BI5": "BI3", "BI6": "BI3", "BI7": "BI3",
}


def _example_for(spec):
    source = EXAMPLE_SOURCE.get(spec.id, spec.id)
    reply = OFFICIAL_EXAMPLES.get(source)
    if reply is None and spec.id.endswith(":*"):
        reply = OFFICIAL_EXAMPLES.get(spec.id[:-2])
    if reply is None:
        return None
    payload, _nn = parse_hex_input(reply, "auto")
    decoded = decode_spec(spec, payload, 0, "john30")
    return {"hex": reply, "expected": decoded["display"],
            "origin": "john30 test_data.cpp" if source == spec.id else "Vecteur john30 adapté",
            "error": decoded["error"]}


def catalog():
    """Return UI metadata, including base types and useful length variants."""
    entries = list(_CATALOG)
    # Default length plus remainder for adjustable string/ignore types.
    for spec in list(_CATALOG):
        if spec.adjustable and spec.family in ("string", "ignore"):
            entries.append(replace(spec, id=spec.id + ":*", size=None))
    # Fixed official string lengths used by the test vectors.
    for base in ("STR", "NTS", "HEX"):
        entries.append(resolve_type(base, 10))
    result = []
    for spec in entries:
        result.append({"type": spec.id, "family": spec.family,
                       "description": spec.description,
                       "length": "*" if spec.size is None else spec.size,
                       "adjustable": spec.adjustable,
                       "example": _example_for(spec)})
    return result


_VARIABLE_LENGTH_BASES = {"STR", "NTS", "HEX", "IGN", "BCD"}


def _length_choice(value):
    """Normalize the global variable-length choice: default, * or 1..31."""
    text = str(value if value is not None else "default").strip().lower()
    if text in ("", "default", "défaut", "catalogue"):
        return None
    if text == "*":
        return "*"
    try:
        size = int(text)
    except (TypeError, ValueError):
        raise ValueError("Longueur invalide : choisir défaut, * ou 1 à 31 octets")
    if not 1 <= size <= 31:
        raise ValueError("Longueur invalide : choisir défaut, * ou 1 à 31 octets")
    return size


def _variable_length_spec(spec, choice, remaining):
    """Apply the global length to one adjustable catalog row."""
    base = spec.id.split(":", 1)[0]
    if base not in _VARIABLE_LENGTH_BASES:
        return spec
    if base != "BCD":
        return resolve_type(base, choice)
    # BCD:* is an extension requested for the converter: materialize the
    # remaining size so replacement and range checks use the actual width.
    size = remaining if choice == "*" else choice
    template = resolve_type("BCD", size if 1 <= size <= 4 else 1)
    suffix = "*" if choice == "*" else str(choice)
    return replace(
        template, id="BCD:" + suffix, size=size,
        description="BCD non signé little-endian sur %d octet%s%s" % (
            size, "s" if size > 1 else "", " (reste du payload)" if choice == "*" else ""),
        replacement=(1 << (size * 8)) - 1 if size > 0 else 0,
        min_raw=0, max_raw=100 ** size - 1 if size > 0 else 0)


def convert_all(text, mode="auto", offset=0, convention="john30", ignore_first=False,
                length="default"):
    """Convert one input with every catalog entry, without any I/O."""
    payload, nn = parse_hex_input(text, mode)
    if isinstance(ignore_first, str):
        flag = ignore_first.strip().lower()
        if flag in ("1", "true", "yes", "on", "oui"):
            ignore_first = True
        elif flag in ("", "0", "false", "no", "off", "non"):
            ignore_first = False
        else:
            raise ValueError("Option IGN:1 invalide")
    else:
        ignore_first = bool(ignore_first)
    offset = int(offset)
    if offset < 0:
        raise ValueError("L'offset doit être positif ou nul")
    offset += 1 if ignore_first else 0
    if offset > len(payload):
        raise ValueError("L'offset dépasse la taille du payload")
    choice = _length_choice(length)
    results = []
    for entry in catalog():
        spec = resolve_type(*parse_type(entry["type"]))
        base = entry["type"].split(":", 1)[0]
        overridden = choice is not None and base in _VARIABLE_LENGTH_BASES
        if overridden:
            spec = _variable_length_spec(spec, choice, len(payload) - offset)
        decoded = decode_spec(spec, payload, offset, convention)
        decoded["catalog_type"] = entry["type"]
        decoded["length_override"] = overridden
        decoded["length"] = (str(choice) if overridden else entry["length"])
        decoded["example"] = entry["example"]
        results.append(decoded)
    return {"input": str(text), "mode": mode, "nn": nn,
            "payload": " ".join("%02x" % byte for byte in payload),
            "offset": offset, "ignore_first": ignore_first,
            "length": "default" if choice is None else str(choice),
            "convention": convention, "results": results}
