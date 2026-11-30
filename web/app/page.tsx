"use client";

import { FormEvent, Fragment, ReactNode, useEffect, useRef, useState } from "react";
import { Article, ChatResponse, askQuestion, fetchArticle } from "./api";

type Message =
  | { role: "user"; text: string }
  | { role: "assistant"; response: ChatResponse }
  | { role: "error"; text: string };

const EXAMPLES = [
  "Can we send customer data to an overseas AI API?",
  "How quickly must we report a data breach?",
  "When is a data protection officer mandatory?",
  "When do the NCA controls require multi-factor authentication?",
  "هل يمكننا إرسال بيانات عملائنا إلى خدمة ذكاء اصطناعي خارج المملكة؟",
];

const TOOL_LABELS: Record<string, string> = {
  search_documents: "Searched",
  get_article: "Read",
  compare_articles: "Compared",
};

// Matches a citation id wherever it appears, so "[PDPL-29(2)(B), TRANSFER-3]" yields two chips.
const CITATION = /\b((?:PDPL|REG|TRANSFER|ETHICS)-[A-Z0-9]+|ECC-\d-\d{1,2}|SAMA-3-\d-\d{1,2})\b/g;

export default function Home() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [openArticle, setOpenArticle] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  async function send(question: string) {
    const text = question.trim();
    if (text.length < 3 || loading) return;
    setInput("");
    setMessages((m) => [...m, { role: "user", text }]);
    setLoading(true);
    try {
      const response = await askQuestion(text);
      setMessages((m) => [...m, { role: "assistant", response }]);
    } catch (e) {
      setMessages((m) => [...m, { role: "error", text: e instanceof Error ? e.message : "Something went wrong." }]);
    } finally {
      setLoading(false);
    }
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    send(input);
  }

  return (
    <div className="shell">
      <header className="header">
        <h1>PDPL &amp; AI Governance Assistant</h1>
        <p>
          Answers from Saudi Arabia&rsquo;s Personal Data Protection Law and its regulations, SDAIA&rsquo;s AI Ethics
          Principles and the NCA and SAMA cybersecurity frameworks, in English or Arabic, with the article behind every claim.
        </p>
      </header>

      <main className="thread" aria-live="polite">
        {messages.length === 0 && (
          <div className="empty">
            <p>Try one of these, or ask your own question.</p>
            <div className="examples">
              {EXAMPLES.map((example) => (
                <button key={example} dir="auto" onClick={() => send(example)}>
                  {example}
                </button>
              ))}
            </div>
          </div>
        )}

        {messages.map((message, i) => {
          if (message.role === "user") return <div key={i} className="bubble user" dir="auto">{message.text}</div>;
          if (message.role === "error") return <div key={i} className="bubble error" role="alert">{message.text}</div>;
          return <AssistantMessage key={i} response={message.response} onCite={setOpenArticle} />;
        })}

        {loading && <div className="bubble assistant pending">Searching the regulations&hellip;</div>}
        <div ref={endRef} />
      </main>

      <form className="composer" onSubmit={onSubmit}>
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask in English or Arabic"
          dir="auto"
          aria-label="Your question"
          maxLength={1000}
        />
        <button type="submit" disabled={loading || input.trim().length < 3}>
          Ask
        </button>
      </form>
      <p className="disclaimer">Information about the regulations, not legal advice.</p>

      {openArticle && <ArticlePanel id={openArticle} onClose={() => setOpenArticle(null)} />}
    </div>
  );
}

function AssistantMessage({ response, onCite }: { response: ChatResponse; onCite: (id: string) => void }) {
  const verified = new Set(response.citations.map((c) => c.id));
  return (
    <div className="bubble assistant">
      {!response.covered && <span className="badge">Not covered by the documents</span>}
      <AnswerText text={response.answer} verified={verified} onCite={onCite} />

      {response.invalid_citations.length > 0 && (
        <p className="warning" role="alert">
          Unverified citation: {response.invalid_citations.join(", ")}. The assistant cited a source it did not
          retrieve, so treat that claim with caution.
        </p>
      )}

      {response.citations.length > 0 && (
        <div className="sources">
          <h2>Sources</h2>
          <ul>
            {response.citations.map((c) => (
              <li key={c.id}>
                <button className="cite" onClick={() => onCite(c.id)}>{c.id}</button>
                <span>{c.title ? `${c.label}: ${c.title}` : c.label}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {response.steps.length > 0 && (
        <details className="steps">
          <summary>
            How this was found ({response.steps.length} {response.steps.length === 1 ? "step" : "steps"},{" "}
            {response.latency_s.toFixed(1)}s)
          </summary>
          <ol>
            {response.steps.map((step, i) => (
              <li key={i} className={step.is_error ? "failed" : undefined}>
                <strong>{TOOL_LABELS[step.tool] ?? step.tool}</strong> {Object.values(step.args).join(" and ")}
                {step.citations.length > 0 && <span className="found"> found {step.citations.join(", ")}</span>}
                {step.is_error && <span className="found"> no such article</span>}
              </li>
            ))}
          </ol>
        </details>
      )}
    </div>
  );
}

/** Renders the answer: paragraphs, bullet lists, **bold**, and clickable [PDPL-29] citations. */
function AnswerText({ text, verified, onCite }: { text: string; verified: Set<string>; onCite: (id: string) => void }) {
  function inline(line: string): ReactNode[] {
    const nodes: ReactNode[] = [];
    line.split(/(\*\*[^*]+\*\*)/g).forEach((piece, p) => {
      if (piece.startsWith("**") && piece.endsWith("**")) {
        nodes.push(<strong key={`b${p}`}>{piece.slice(2, -2)}</strong>);
        return;
      }
      let last = 0;
      for (const match of piece.matchAll(CITATION)) {
        const id = match[1];
        nodes.push(piece.slice(last, match.index));
        nodes.push(
          verified.has(id) ? (
            <button key={`c${p}-${match.index}`} className="cite" onClick={() => onCite(id)}>{id}</button>
          ) : (
            <span key={`c${p}-${match.index}`} className="cite unverified" title="Not retrieved during this answer">{id}</span>
          ),
        );
        last = match.index + match[0].length;
      }
      nodes.push(piece.slice(last));
    });
    return nodes;
  }

  const blocks: ReactNode[] = [];
  let bullets: string[] = [];
  const flush = () => {
    if (bullets.length) {
      blocks.push(<ul key={`u${blocks.length}`} dir="auto">{bullets.map((b, i) => <li key={i} dir="auto">{inline(b)}</li>)}</ul>);
      bullets = [];
    }
  };
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    const bullet = line.match(/^(?:[-*•]|\d+[.)])\s+(.*)$/);
    if (bullet) {
      bullets.push(bullet[1]);
    } else if (line) {
      flush();
      blocks.push(<p key={`p${blocks.length}`} dir="auto">{inline(line.replace(/^#+\s*/, ""))}</p>);
    }
  }
  flush();
  return <div className="answer">{blocks.map((b, i) => <Fragment key={i}>{b}</Fragment>)}</div>;
}

function ArticlePanel({ id, onClose }: { id: string; onClose: () => void }) {
  const [article, setArticle] = useState<Article | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    setArticle(null);
    setError("");
    fetchArticle(id).then(setArticle).catch((e) => setError(e.message));
  }, [id]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="overlay" onClick={onClose}>
      <aside className="panel" role="dialog" aria-label={`Source ${id}`} onClick={(e) => e.stopPropagation()}>
        <div className="panel-head">
          <div>
            <span className="cite static">{id}</span>
            <h2>{article ? article.label : "Loading…"}</h2>
            {article?.title && <p>{article.title}</p>}
          </div>
          <button className="close" onClick={onClose} aria-label="Close source">Close</button>
        </div>
        {error && <p className="warning">{error}</p>}
        {article && <p className="panel-note">Official English version of the source text.</p>}
        {article && <pre className="article-text">{article.text}</pre>}
      </aside>
    </div>
  );
}
