"""Build the narrated packet-flow video (MP4) and a captioned GIF from the frames made by diagrams.py.

Usage:  python docs/solution/build/video.py
Needs:  Windows (System.Speech voice "Microsoft Zira Desktop") and ffmpeg on PATH or FFMPEG env var.
Writes: docs/solution/packet-flow-narrated.mp4, docs/solution/packet-flow.gif, docs/solution/narration-script.txt
"""
from __future__ import annotations

import os
import shutil
import subprocess
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
FRAMES = HERE / "frames"
AUDIO = HERE / "audio"
FFMPEG = os.environ.get("FFMPEG") or shutil.which("ffmpeg") or "ffmpeg"
VOICE = "Microsoft Zira Desktop"

NARRATION: list[tuple[str, str]] = [
    ("00-overview.png",
     "This is the CloudOps agent: one governed AI engineer for AWS. It runs in the Mumbai region, reads an incident from ServiceNow, "
     "investigates the AWS resources behind it in Mumbai, Singapore, North Virginia and Frankfurt, proposes a fix, waits for the TechOPS team to approve, "
     "then applies and verifies that fix. Let's follow one incident, step by step."),
    ("01.png",
     "Step one. A caller reports that the billing website is down. The incident is raised with category "
     "Infrastructure, and the Application and Environment fields that identify the system."),
    ("02.png",
     "Step two. A ServiceNow business rule picks up the incident. It signs the event with an H MAC "
     "signature, using a shared secret, and posts it over HTTPS to the agent's intake endpoint."),
    ("03.png",
     "Step three. AWS W A F admits requests only from ServiceNow's IP address. The intake function then "
     "checks the signature and the timestamp, and reads the ticket again from ServiceNow rather than "
     "trusting the message body."),
    ("04.png",
     "Step four. Intake starts one Step Functions run for this incident, and assigns the ticket to the "
     "agent, so everyone can see that work has started."),
    ("05.png",
     "Step five. The investigate function assumes a read-only role in the target account. It searches all four "
     "managed regions for resources with the incident's Application and Environment tags, and runs a deterministic health sweep: "
     "server state, services, containers, databases, and Lambda errors and throttles."),
    ("06.png",
     "Step six. Amazon Nova, on Bedrock, reasons over that evidence. It can call read-only tools and "
     "playbooks, but it cannot change anything. It finishes by submitting structured findings: the root "
     "cause, and either a proposed fix or a clear reason why it cannot fix the problem."),
    ("07.png",
     "Step seven. The findings and the proposed fix are written back to ServiceNow. The workflow now "
     "pauses and waits for a human decision, for up to four hours."),
    ("08.png",
     "Step eight. A TechOPS engineer reviews the proposal: what will change, on which resource, and why. "
     "Only members of the TechOPS group see the Approve fix and Reject fix buttons."),
    ("09.png",
     "Step nine. The approval is signed and sent to the approval endpoint. The agent checks that the "
     "approver is in the TechOPS group, and that the proposal has not changed since it was shown."),
    ("10.png",
     "Step ten. The approval resumes the paused workflow. It carries a hash of the exact action that was "
     "approved, so nothing different can be run in its place."),
    ("11.png",
     "Step eleven. The execute function checks the kill switch, and that the resource is opted in with "
     "the tag cloudops managed equals true. It checks the live state again, assumes the fix role, runs "
     "the action once in the region where the resource lives, and then verifies that the problem is really gone."),
    ("12.png",
     "Step twelve. Close out writes what was done, in plain English, and resolves the ticket. If anything "
     "failed, was rejected, or was blocked, the ticket is handed to TechOPS with the reason instead."),
    ("99-architecture.png",
     "That is the full flow. The AI only reads and reasons. A human approves every change. And a "
     "deterministic executor, with its own tightly scoped role, applies only what was approved, and "
     "proves the result."),
]
PAD = 0.7  # seconds of silence after each line


def tts(text: str, wav: Path) -> None:
    ps = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$s.SelectVoice('{VOICE}'); $s.Rate = 0; "
        f"$s.SetOutputToWaveFile('{wav}'); $s.Speak([IO.File]::ReadAllText('{wav.with_suffix('.txt')}')); $s.Dispose()"
    )
    wav.with_suffix(".txt").write_text(text, encoding="utf-8")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)


def seconds(wav: Path) -> float:
    with wave.open(str(wav)) as w:
        return w.getnframes() / w.getframerate()


def run(args: list[str]) -> None:
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def main() -> None:
    AUDIO.mkdir(exist_ok=True)
    clips, script = [], []
    for i, (frame, text) in enumerate(NARRATION):
        wav = AUDIO / f"{i:02d}.wav"
        tts(text, wav)
        dur = seconds(wav) + PAD
        clip = AUDIO / f"{i:02d}.mp4"
        run(["-loop", "1", "-framerate", "25", "-i", str(FRAMES / frame), "-i", str(wav),
             "-af", f"apad=pad_dur={PAD}", "-t", f"{dur:.2f}",
             "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p", "-r", "25",
             "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "1", str(clip)])
        clips.append((clip, dur, frame))
        script.append(f"[{frame}]  {text}")
    lst = AUDIO / "list.txt"
    lst.write_text("".join(f"file '{c.as_posix()}'\n" for c, _, _ in clips), encoding="utf-8")
    mp4 = OUT / "packet-flow-narrated.mp4"
    run(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart", str(mp4)])
    (OUT / "narration-script.txt").write_text(
        "CloudOps agent: packet flow narration (voice: Microsoft Zira, Windows built-in)\n\n" + "\n\n".join(script) + "\n",
        encoding="utf-8")

    # GIF: same frames, captions are on the images, 3.5 s per step (overview and closing frame 5 s)
    glst = AUDIO / "gif.txt"
    lines = []
    for _, _, frame in clips:
        hold = 5 if frame.startswith(("00", "99")) else 3.5
        lines.append(f"file '{(FRAMES / frame).as_posix()}'\nduration {hold}\n")
    lines.append(f"file '{(FRAMES / clips[-1][2]).as_posix()}'\n")
    glst.write_text("".join(lines), encoding="utf-8")
    pal = AUDIO / "palette.png"
    vf = "scale=1280:-1:flags=lanczos"
    run(["-f", "concat", "-safe", "0", "-i", str(glst), "-vf", f"{vf},palettegen=max_colors=128", str(pal)])
    run(["-f", "concat", "-safe", "0", "-i", str(glst), "-i", str(pal),
         "-lavfi", f"{vf}[x];[x][1:v]paletteuse=dither=none", "-loop", "0", str(OUT / "packet-flow.gif")])
    total = sum(d for _, d, _ in clips)
    print(f"mp4 {mp4.stat().st_size/1e6:.1f} MB, {total/60:.1f} min; gif {(OUT/'packet-flow.gif').stat().st_size/1e6:.1f} MB")


if __name__ == "__main__":
    main()
