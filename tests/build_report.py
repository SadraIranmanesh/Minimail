"""Generate a <=3-page PDF from measured CSV and captured packet evidence only."""
import argparse
import csv
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak,
)
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
NAVY = colors.HexColor("#183147")
TEAL = colors.HexColor("#12685f")
MUTED = colors.HexColor("#526477")
BORDER = colors.HexColor("#dce4e9")


def read_csv(path):
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def signed_hash(row):
    return "Match" if row["sha256"] == row["received_sha256"] and row["sha256"] else "Not verified"


def build(output):
    rows = read_csv(ROOT / "results/results.csv")
    packets = read_csv(ROOT / "results/docker/packet-evidence.csv")
    local = [r for r in rows if r["condition"] == "local_loopback_no_netem" and r["result"] == "success"]
    normal = [r for r in rows if r["condition"] == "docker_normal" and r["result"] == "success"]
    loss = [r for r in rows if r["condition"] == "docker_loss_1pct_delay_10ms" and r["result"] == "success"]
    required = {"TCP_SYN", "TCP_SYN_ACK", "TCP_ACK", "DNS_QUERY", "DNS_RESPONSE"}

    def has_capture(row, extra=()):
        name = row["run_id"] + ".pcap"
        pcap = ROOT / "results/docker" / name
        kinds = {p["kind"] for p in packets if p["pcap"] == name}
        return (pcap.is_file() and pcap.stat().st_size > 24
                and row["file_bytes"] == "1048576" and signed_hash(row) == "Match"
                and required.union(extra).issubset(kinds))

    normals_with_capture = [r for r in normal if has_capture(r)]
    loss_with_retrans = [r for r in loss if has_capture(r, ("TCP_RETRANSMISSION",))]
    n = normals_with_capture[-1] if normals_with_capture else None
    l = loss_with_retrans[-1] if loss_with_retrans else None
    complete = bool(n and l)
    fault = [r for r in rows if r["condition"] in {"local_interserver_disconnect", "docker_interserver_disconnect"}]
    docker_fault = [r for r in fault if r["condition"] == "docker_interserver_disconnect" and r["result"] == "failure"]
    fault_log = ROOT / "results/docker/docker-disconnect.log"
    full = bool(complete and docker_fault and fault_log.exists() and
                "PASS: real inter-server transfer interrupted" in fault_log.read_text(encoding="utf-8"))
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle("TitleX", fontName="Helvetica-Bold", fontSize=25,
                              leading=28, textColor=NAVY, spaceAfter=8))
    styles.add(ParagraphStyle("SubtitleX", fontName="Helvetica", fontSize=10,
                              leading=14, textColor=MUTED, spaceAfter=12))
    styles.add(ParagraphStyle("H2X", fontName="Helvetica-Bold", fontSize=14,
                              leading=18, textColor=TEAL, spaceBefore=12, spaceAfter=7))
    styles.add(ParagraphStyle("BodyX", fontName="Helvetica", fontSize=10.4,
                              leading=15, textColor=NAVY, spaceAfter=7))
    styles.add(ParagraphStyle("SmallX", fontName="Helvetica", fontSize=9,
                              leading=12, textColor=MUTED, spaceAfter=6))
    styles.add(ParagraphStyle("CellX", fontName="Helvetica", fontSize=9,
                              leading=12, textColor=NAVY))
    styles.add(ParagraphStyle("HeadCellX", fontName="Helvetica-Bold", fontSize=9,
                              leading=12, textColor=colors.white))
    story = []
    def p(value, style="BodyX"):
        story.append(Paragraph(value, styles[style]))
    def heading(value):
        p(value, "H2X")
    def table(headers, data, widths):
        def cell(x, head=False):
            return Paragraph(escape(str(x)), styles["HeadCellX" if head else "CellX"])
        content = [[cell(x, True) for x in headers]] + [[cell(x) for x in row] for row in data]
        t = Table(content, colWidths=[w*mm for w in widths], hAlign="LEFT", repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0,0), (-1,0), NAVY),
            ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor("#f3f7f8")]),
            ("VALIGN", (0,0), (-1,-1), "TOP"),
            ("LINEBELOW", (0,0), (-1,0), .5, BORDER),
            ("INNERGRID", (0,1), (-1,-1), .25, BORDER),
            ("BOX", (0,0), (-1,-1), .4, BORDER),
            ("LEFTPADDING", (0,0), (-1,-1), 7),
            ("RIGHTPADDING", (0,0), (-1,-1), 7),
            ("TOPPADDING", (0,0), (-1,-1), 6),
            ("BOTTOMPADDING", (0,0), (-1,-1), 6),
        ]))
        story.append(t)
        story.append(Spacer(1, 5*mm))

    p("MiniMail | Network validation", "TitleX")
    p("Computer Networks course - Project 1 / Section 9", "SubtitleX")
    p("<b>Status: " + ("Docker capture and disconnection evidence available."
                          if full else "Partial evidence: remaining Docker measurements are explicitly pending.") + "</b>")
    heading("1. Method and integrity")
    p("A deterministic 1 MiB (1,048,576-byte) binary file is sent by the CLI protocol, "
      "relayed between mail servers, downloaded via FETCH, and independently hashed at the destination. "
      "A measurement starts before sender login and ends after the receiver verifies the downloaded file; "
      "SEND and FETCH durations are also kept separately in results.csv.")
    p("Local verification used the actual course reference program, extracted unchanged from "
      "minimail-reference:1.0, with real TCP/UDP loopback sockets. A raw TCP port adapter allowed "
      "the reference server to coexist with mail-a and mail-b. This is not a Docker or netem result.")
    heading("2. Observed local results")
    if local:
        # Keep at most one latest measurement per route in the report.
        per_route = {r["route"]: r for r in local}
        sample = list(per_route.values())[:6]
        table(["Route","Bytes","End-to-end (s)","SEND (s)","SHA-256"],
              [[r["route"], r["file_bytes"], f"{float(r['duration_seconds']):.4f}",
                f"{float(r['send_seconds']):.4f}", signed_hash(r)] for r in sample],
              [44,28,37,29,30])
        p("Fixture SHA-256:", "SmallX")
        p(escape(sample[0]["sha256"]), "SmallX")
    else:
        p("No local measurements available.")
    heading("3. Fault behavior")
    if fault:
        r = (docker_fault or fault)[-1]
        p("Observed fault condition: <b>" + escape(r["condition"].replace("_"," ")) + "</b>. "
          "Result: " + escape(r["result"]) + ". Reason: " + escape(r["reason"] or "See test log") + ".")
    else:
        p("No fault measurements available.")
    p("Automated socket tests also check malformed metadata, incorrect hash with a synchronized next "
      "command, partial receive timeout, no incomplete inbox entry, duplicate UUID, persistence, "
      "and staging cleanup. Evidence: results/final/part3-output.txt and part3-server.log.", "SmallX")
    story.append(PageBreak())
    p("Docker traffic experiment", "TitleX")
    p("Required trial: normal network versus 10 ms delay and 1% packet loss", "SubtitleX")
    heading("4. Experimental configuration")
    p("The runner captures eth0 traffic inside mail-a with tcpdump, uses fresh accounts and a cleared "
      "DNS cache, and applies netem to the egress of both mail-a and mail-b only. The official c.test "
      "reference is not impaired. TCP reliability is handled by the operating system; no application "
      "retransmission or automatic delivery retry is introduced.")
    if complete:
        table(["Condition","Bytes","End-to-end (s)","SHA-256"],
              [["Normal",n["file_bytes"],n["duration_seconds"],signed_hash(n)],
               ["Delay 10 ms / loss 1%",l["file_bytes"],l["duration_seconds"],signed_hash(l)]],
              [66,30,40,32])
        delta = float(l["duration_seconds"]) - float(n["duration_seconds"])
        p(f"Observed end-to-end difference (loss minus normal): {delta:+.4f} s. "
          "This is a measurement of the selected captured trials, not a general performance guarantee.")
    else:
        table(["Condition","Bytes","Measured time","Integrity"],
              [["Docker normal", "1,048,576", n["duration_seconds"]+" s" if n else "Pending",
                signed_hash(n) if n else "Pending"],
               ["Docker 10 ms / 1% loss", "1,048,576",
                l["duration_seconds"]+" s" if l else "Pending",signed_hash(l) if l else "Pending"]],
              [66,30,40,32])
        p("<b>Important:</b> the original preparation environment had no Docker engine or raw-packet "
          "capture privileges. Local loopback measurements must not be presented as Docker baseline "
          "or packet-loss measurements. No synthetic PCAP or packet number is included.")
    heading("5. Packet evidence")
    if complete:
        selected = [p for p in packets if p["pcap"] == l["run_id"]+".pcap"]
        kinds = ["TCP_SYN", "TCP_SYN_ACK", "TCP_ACK", "DNS_QUERY", "DNS_RESPONSE", "TCP_RETRANSMISSION"]
        evidence = []
        for kind in kinds:
            matching = [p for p in selected if p["kind"] == kind]
            if matching:
                v = matching[0]
                evidence.append([kind, v["frame"], v["tcp_stream"] or "-", v["src"]+" > "+v["dst"]])
        p("Capture: " + escape(l["run_id"]+".pcap"), "SmallX")
        table(["Evidence","Frame #","Stream","Source > destination"], evidence, [55,24,23,66])
        p("Full evidence, including DNS responses and additional retransmissions, is in "
          "results/docker/packet-evidence.csv. Open the corresponding PCAP and use the exact frame numbers.")
    else:
        p("PCAP, TCP handshake frame numbers, DNS query/response frame numbers, and observed retransmission "
          "frame numbers are pending a genuine Docker run. The report generator adds them only from captured data.")
    heading("6. Reproduction")
    p("From the repository root, load the official image and run docker compose up --build -d. "
      "Then run python -m tests.run_docker_experiment on an isolated Docker-enabled host. "
      "The runner stores captures, packet-evidence.csv, qdisc logs, transfer logs and server logs; "
      "it removes its netem configuration and regenerates this report. Install reportlab "
      "(requirements-report.txt) before running.")
    p("The course specification (minimail.pdf, sections 5.8, 8, 9 and 10) defines the acceptance criteria. "
      "Review the README and compliance checklist before submission.", "SmallX")
    output.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(output), pagesize=A4, leftMargin=21*mm, rightMargin=21*mm,
                            topMargin=16*mm, bottomMargin=18*mm, title="MiniMail network validation")
    def footer(canvas, doc):
        width, _ = A4
        canvas.setStrokeColor(BORDER)
        canvas.line(21*mm, 12*mm, width-21*mm, 12*mm)
        canvas.setFillColor(MUTED)
        canvas.setFont("Helvetica", 8)
        canvas.drawString(21*mm, 8*mm, "MiniMail - measured evidence and reproducibility")
        canvas.drawRightString(width-21*mm, 8*mm, f"Page {doc.page}")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    print(f"Network report generated: {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "results/network-report.pdf")
    args = parser.parse_args()
    build(args.output)


if __name__ == "__main__":
    main()
