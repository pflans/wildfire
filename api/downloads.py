"""Shared pieces of the export/download endpoints (#11): the format argument, file responses
and their OpenAPI description."""
import io

import marshmallow as ma
from flask import send_file

import report_export
from api.errors import abort

MIMETYPES = {
    "zip": "application/zip",
    "pdf": "application/pdf",
    "html": "text/html",
}
_BINARY = {"schema": {"type": "string", "format": "binary"}}


class FormatArgsSchema(ma.Schema):
    format = ma.fields.String(
        load_default="html", validate=ma.validate.OneOf(("html", "pdf")),
        metadata={"description": "html (default) or pdf"},
    )
    disposition = ma.fields.String(
        load_default="attachment", validate=ma.validate.OneOf(("attachment", "inline")),
        metadata={"description": "attachment (default) downloads the file; inline asks the "
                                 "browser to show it, e.g. a PDF in a new tab"},
    )


def file_responses(description, *kinds):
    """A @blp.doc(responses=...) entry for a 200 that returns a file of one of `kinds`."""
    return {"200": {
        "description": description,
        "content": {MIMETYPES[k]: _BINARY for k in kinds},
        "headers": {"Content-Disposition": {
            "description": "attachment; filename=... (or inline; filename=...)", "schema": {"type": "string"}}},
    }}


def send(data_or_file, kind, filename, inline=False):
    """A file response from bytes, a file path, or an open binary file object. An attachment
    unless `inline`, which lets the browser show it instead of downloading it."""
    fileobj = io.BytesIO(data_or_file) if isinstance(data_or_file, bytes) else data_or_file
    return send_file(fileobj, mimetype=MIMETYPES[kind], as_attachment=not inline,
                     download_name=filename)


def pdf_or_503(render, *args):
    try:
        return render(*args)
    except report_export.PdfError as exc:
        abort(503, str(exc))
