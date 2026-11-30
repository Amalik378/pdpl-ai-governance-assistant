// Types and calls for the FastAPI backend (see src/pdpl_rag/api.py).

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type Citation = { id: string; label: string; title: string };
export type Step = { tool: string; args: Record<string, string>; citations: string[]; is_error: boolean };
export type ChatResponse = {
  answer: string;
  covered: boolean;
  citations: Citation[];
  invalid_citations: string[];
  steps: Step[];
  model: string;
  usage: { input_tokens?: number; output_tokens?: number };
  latency_s: number;
};
export type Article = { id: string; label: string; title: string; text: string };

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, init);
  } catch {
    throw new Error("Could not reach the assistant's server. Is the API running?");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = typeof body?.detail === "string" ? body.detail : `Request failed (${response.status})`;
    throw new Error(detail);
  }
  return response.json();
}

export function askQuestion(question: string): Promise<ChatResponse> {
  return request("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question }),
  });
}

export function fetchArticle(id: string): Promise<Article> {
  return request(`/api/articles/${encodeURIComponent(id)}`);
}
