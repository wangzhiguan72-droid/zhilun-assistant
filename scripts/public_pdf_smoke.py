"""Synthetic public PDF through the paper-only endpoint for release builds."""
import io
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import app


@matplotlib.rc_context({"pdf.use14corefonts": True, "font.sans-serif": ["Helvetica"]})
def main() -> int:
    # Keep this English fixture independent of the OS-specific CJK font
    # preferences set by app.py. PDF core fonts need no platform font file.
    fig = plt.figure(figsize=(8, 5))
    fig.text(0.1, 0.8, "Abstract. This synthetic sample contains 96 observations.")
    fig.text(0.1, 0.6, "Methods. We applied a t test to the synthetic data.")
    fig.text(0.1, 0.4, "Results. The difference was p = 0.03.")
    pdf = io.BytesIO()
    try:
        fig.savefig(pdf, format="pdf")
    finally:
        plt.close(fig)
    pdf.seek(0)
    response = app.test_client().post(
        "/api/check_paper_only",
        data={"paper": (pdf, "synthetic.pdf")},
        content_type="multipart/form-data",
    )
    payload = response.get_json() or {}
    excerpt = (payload.get("paper_claims") or {}).get("raw_text_excerpt", "")
    valid = response.status_code == 200 and payload.get("ok") is True
    valid = valid and "96 observations" in excerpt and "p = 0.03" in excerpt
    print("public_pdf_smoke: %d 通过 / %d 失败" % (1 if valid else 0, 0 if valid else 1))
    if not valid:
        print("status=%s ok=%r excerpt=%r" % (response.status_code, payload.get("ok"), excerpt[:250]))
    return 0 if valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
