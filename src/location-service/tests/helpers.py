"""Test helpers: phone-like photos with GPS and dates in their EXIF."""

import io
from fractions import Fraction

import location_service as ls
from PIL import Image
from PIL.TiffImagePlugin import IFDRational


def photo(lat=None, lon=None, taken=None, offset=None, error=None, fmt="JPEG"):
    """A small image with GPS and date written into its EXIF, as a phone would."""
    image = Image.new("RGB", (32, 32), "steelblue")
    exif = Image.Exif()
    if lat is not None:

        def dms(x):
            x = abs(x)
            d = int(x)
            m = int((x - d) * 60)
            s = (x - d - m / 60) * 3600
            return tuple(IFDRational(Fraction(v).limit_denominator(10000)) for v in (d, m, s))

        gps = exif.get_ifd(ls.GPS_IFD)
        gps.update(
            {
                ls.GPS_LAT_REF: "N" if lat >= 0 else "S",
                ls.GPS_LAT: dms(lat),
                ls.GPS_LON_REF: "E" if lon >= 0 else "W",
                ls.GPS_LON: dms(lon),
            }
        )
        if error is not None:
            gps[ls.GPS_ERROR] = IFDRational(Fraction(error))
    if taken:
        details = exif.get_ifd(ls.EXIF_IFD)
        details[ls.DATETIME_ORIGINAL] = taken
        if offset:
            details[ls.OFFSET_ORIGINAL] = offset
    buf = io.BytesIO()
    image.save(buf, format=fmt, exif=exif)
    return buf.getvalue()
