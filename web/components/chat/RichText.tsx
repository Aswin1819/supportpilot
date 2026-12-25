// Renders the small subset of markdown the agent uses (paragraphs, **bold**,
// "- " and "1. " lists) plus [policy:section] citations as chips.
// It builds React nodes only, never HTML strings, so model output cannot inject markup.
// Bare https:// URLs become links that show the full URL (no hidden link text).

import { BookOpen } from "lucide-react";
import * as React from "react";

const INLINE = /(\*\*[^*]+\*\*|\[policy:[a-z0-9-]+\]|https:\/\/[^\s<>()"]+)/g;

function inline(text: string, keyBase: string): React.ReactNode[] {
  return text.split(INLINE).map((part, i) => {
    const key = `${keyBase}-${i}`;
    if (part.startsWith("**") && part.endsWith("**")) {
      return <strong key={key}>{part.slice(2, -2)}</strong>;
    }
    const cite = /^\[policy:([a-z0-9-]+)\]$/.exec(part);
    if (cite) {
      return (
        <span
          key={key}
          className="mx-0.5 inline-flex items-center gap-1 rounded bg-accent-soft px-1.5 py-px align-baseline text-xs font-medium text-accent-soft-foreground"
          title={`Store policy: ${cite[1]}`}
        >
          <BookOpen className="size-3" aria-hidden />
          {cite[1].replace(/-/g, " ")}
        </span>
      );
    }
    if (part.startsWith("https://")) {
      const url = part.replace(/[.,;:!?]+$/, ""); // keep sentence punctuation out of the link
      return (
        <React.Fragment key={key}>
          <a
            href={url}
            target="_blank"
            rel="noopener noreferrer nofollow"
            className="font-medium break-all text-accent underline underline-offset-2 hover:no-underline"
          >
            {url}
          </a>
          {part.slice(url.length)}
        </React.Fragment>
      );
    }
    return part;
  });
}

type Segment = { kind: "p" | "ul" | "ol"; lines: string[] };

const BULLET = /^\s*[-*] /;
const NUMBER = /^\s*\d+\. /;

/** Group consecutive lines into paragraphs and lists. */
function segments(text: string): Segment[] {
  const out: Segment[] = [];
  for (const line of text.trim().split("\n")) {
    if (!line.trim()) {
      out.push({ kind: "p", lines: [] }); // blank line ends the current segment
      continue;
    }
    const kind = BULLET.test(line) ? "ul" : NUMBER.test(line) ? "ol" : "p";
    const last = out[out.length - 1];
    if (last && last.kind === kind && last.lines.length) last.lines.push(line);
    else out.push({ kind, lines: [line] });
  }
  return out.filter((s) => s.lines.length);
}

export default function RichText({ text }: { text: string }) {
  return (
    <div className="space-y-2">
      {segments(text).map((seg, s) =>
        seg.kind === "p" ? (
          <p key={s}>
            {seg.lines.map((l, i) => (
              <React.Fragment key={i}>
                {i > 0 && <br />}
                {inline(l, `${s}-${i}`)}
              </React.Fragment>
            ))}
          </p>
        ) : (
          React.createElement(
            seg.kind,
            {
              key: s,
              className: `${seg.kind === "ol" ? "list-decimal" : "list-disc"} space-y-1 pl-5`,
            },
            seg.lines.map((l, i) => (
              <li key={i}>{inline(l.replace(/^\s*(?:[-*]|\d+\.) /, ""), `${s}-${i}`)}</li>
            )),
          )
        ),
      )}
    </div>
  );
}
