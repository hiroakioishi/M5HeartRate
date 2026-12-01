"""アプリアイコン（ハート + パルス波形 + "M5"）を生成する。

    cd app; .\\.venv\\Scripts\\python tools\\make_icon.py

出力: assets/icon.png（512px、ウィンドウ用）、assets/icon.ico（16〜256px、exe 用）
注意: QT_QPA_PLATFORM=offscreen ではフォントが読めず文字が□になるので、通常の環境で実行する。
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)

SIZE = 512
ASSETS = Path(__file__).resolve().parent.parent / "assets"
ICO_SIZES = [16, 24, 32, 48, 64, 128, 256]


def heart_path() -> QPainterPath:
    p = QPainterPath()
    p.moveTo(256, 482)
    p.cubicTo(118, 380, 22, 290, 22, 178)
    p.cubicTo(22, 92, 88, 30, 166, 30)
    p.cubicTo(208, 30, 238, 52, 256, 84)
    p.cubicTo(274, 52, 304, 30, 346, 30)
    p.cubicTo(424, 30, 490, 92, 490, 178)
    p.cubicTo(490, 290, 394, 380, 256, 482)
    p.closeSubpath()
    return p


def pulse_path() -> QPainterPath:
    # 心電図風: 平坦 → 小さな山 → 鋭いスパイク → 谷 → 戻り
    pts = [
        (8, 178), (120, 178), (146, 152), (172, 178), (196, 178),
        (228, 62), (264, 258), (294, 150), (314, 178), (504, 178),
    ]
    p = QPainterPath(QPointF(*pts[0]))
    for x, y in pts[1:]:
        p.lineTo(x, y)
    return p


def render() -> QImage:
    img = QImage(SIZE, SIZE, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    qp = QPainter(img)
    qp.setRenderHint(QPainter.Antialiasing)
    qp.setRenderHint(QPainter.TextAntialiasing)

    # ハート（上が明るい赤のグラデーション + 濃い縁）
    grad = QLinearGradient(0, 30, 0, 482)
    grad.setColorAt(0.0, QColor("#ff5a6e"))
    grad.setColorAt(1.0, QColor("#c3122f"))
    qp.setBrush(QBrush(grad))
    qp.setPen(QPen(QColor("#7a0a1c"), 10))
    qp.drawPath(heart_path())

    # パルス波形（影 → 白線）
    pulse = pulse_path()
    qp.setBrush(Qt.NoBrush)
    qp.setPen(QPen(QColor(60, 0, 10, 150), 40, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    qp.drawPath(pulse.translated(0, 6))
    qp.setPen(QPen(QColor("#ffffff"), 26, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    qp.drawPath(pulse)

    # "M5" の文字（影 → 白文字）
    font = QFont("Segoe UI", 1)
    font.setPixelSize(128)
    font.setWeight(QFont.Black)
    qp.setFont(font)
    text_rect = QRectF(0, 282, SIZE, 128)
    qp.setPen(QColor(60, 0, 10, 160))
    qp.drawText(text_rect.translated(0, 6), Qt.AlignHCenter | Qt.AlignVCenter, "M5")
    qp.setPen(QColor("#ffffff"))
    qp.drawText(text_rect, Qt.AlignHCenter | Qt.AlignVCenter, "M5")

    qp.end()
    return img


def to_pil(img: QImage) -> Image.Image:
    buf = QBuffer()
    buf.open(QBuffer.ReadWrite)
    img.save(buf, "PNG")
    return Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA")


def main() -> int:
    QGuiApplication(sys.argv)
    ASSETS.mkdir(parents=True, exist_ok=True)
    pil = to_pil(render())
    pil.save(ASSETS / "icon.png")
    pil.save(ASSETS / "icon.ico", sizes=[(s, s) for s in ICO_SIZES])
    print(f"生成しました: {ASSETS / 'icon.png'}, {ASSETS / 'icon.ico'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
