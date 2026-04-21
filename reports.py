"""reports.py — Chart generation and CSV export."""
from __future__ import annotations

import io
import csv
import sqlite3
from datetime import datetime


def pie_chart(user_id: int, db_path: str) -> io.BytesIO | None:
    """Return a BytesIO PNG with a spending pie chart for the current month."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    month = datetime.today().strftime("%Y-%m")
    conn  = sqlite3.connect(db_path)
    rows  = conn.execute(
        "SELECT category, SUM(amount) FROM transactions "
        "WHERE user_id=? AND date LIKE ? GROUP BY category",
        (user_id, f"{month}%")
    ).fetchall()
    conn.close()

    if not rows:
        return None

    labels  = [r[0] for r in rows]
    values  = [r[1] for r in rows]
    total   = sum(values)

    colors = [
        "#FF6B6B","#4ECDC4","#45B7D1","#96CEB4",
        "#FFEAA7","#DDA0DD","#98D8C8","#F7DC6F","#BB8FCE"
    ]

    fig, ax = plt.subplots(figsize=(8, 6), dpi=120)
    wedges, texts, autotexts = ax.pie(
        values,
        labels=labels,
        autopct=lambda p: f"R$ {p*total/100:.0f}\n({p:.1f}%)",
        colors=colors[:len(labels)],
        startangle=140,
        pctdistance=0.82,
    )
    for t in texts:
        t.set_fontsize(10)
    for t in autotexts:
        t.set_fontsize(8)

    ax.set_title(
        f"Gastos por Categoria\n{month}  •  Total: R$ {total:.2f}",
        fontsize=13, fontweight="bold", pad=15
    )
    plt.tight_layout()

    buf = io.BytesIO()
    plt.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return buf


def export_csv(user_id: int, db_path: str) -> tuple[io.BytesIO, str]:
    """Export all transactions as CSV. Returns (BytesIO, filename)."""
    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT date, description, amount, category, place, source, reconciled, created_at "
        "FROM transactions WHERE user_id=? ORDER BY date DESC",
        (user_id,)
    ).fetchall()
    conn.close()

    buf    = io.BytesIO()
    writer = csv.writer(io.TextIOWrapper(buf, encoding="utf-8-sig", newline="", write_through=True))
    writer.writerow(["Data","Descrição","Valor","Categoria","Local","Fonte","Conciliado","Registrado em"])
    for r in rows:
        writer.writerow([
            r[0], r[1], f"R$ {r[2]:.2f}", r[3],
            r[4] or "", r[5],
            "Sim" if r[6] else "Não",
            r[7],
        ])

    buf.seek(0)
    fname = f"despesas_{datetime.today().strftime('%Y%m')}.csv"
    return buf, fname
