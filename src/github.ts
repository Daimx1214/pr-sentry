import * as https from "https";

/** The PR shape the agent works on, whichever source it came from. */
export interface PullRequest {
  number: number;
  title: string;
  body: string;
  author: string;
  htmlUrl: string;
  baseBranch: string;
  headBranch: string;
  linkedIssue: { number: number; title: string; body: string } | null;
  diff: string;
  source: "fixture" | "github";
}

function ghRequest(token: string, urlPath: string, accept: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const req = https.request({
      hostname: "api.github.com", path: urlPath, method: "GET",
      headers: { "Authorization": `Bearer ${token}`, "Accept": accept, "User-Agent": "pr-sentry" },
    }, (res) => {
      let data = "";
      res.on("data", (c) => (data += c));
      res.on("end", () => (res.statusCode && res.statusCode < 300 ? resolve(data) : reject(new Error(`GitHub API ${res.statusCode}: ${data.slice(0, 200)}`))));
    });
    req.on("error", reject);
    req.end();
  });
}

/** Live mode: fetch a real PR (metadata + unified diff) from the GitHub API. */
export async function fetchGithubPr(token: string, repo: string, number: number): Promise<PullRequest> {
  const meta = JSON.parse(await ghRequest(token, `/repos/${repo}/pulls/${number}`, "application/vnd.github+json"));
  const diff = await ghRequest(token, `/repos/${repo}/pulls/${number}`, "application/vnd.github.diff");
  let linkedIssue: PullRequest["linkedIssue"] = null;
  const m = String(meta.body ?? "").match(/(?:close[sd]?|fixe[sd]?|resolve[sd]?)\s+#(\d+)/i);
  if (m) {
    try {
      const issue = JSON.parse(await ghRequest(token, `/repos/${repo}/issues/${m[1]}`, "application/vnd.github+json"));
      linkedIssue = { number: issue.number, title: issue.title, body: issue.body ?? "" };
    } catch { /* issue fetch is best-effort */ }
  }
  return {
    number: meta.number, title: meta.title, body: meta.body ?? "", author: meta.user?.login ?? "unknown",
    htmlUrl: meta.html_url, baseBranch: meta.base?.ref ?? "", headBranch: meta.head?.ref ?? "",
    linkedIssue, diff, source: "github",
  };
}

function ghWrite(token: string, method: string, urlPath: string, body: unknown): Promise<string> {
  return new Promise((resolve, reject) => {
    const payload = JSON.stringify(body);
    const req = https.request({
      hostname: "api.github.com", path: urlPath, method,
      headers: { "Authorization": `Bearer ${token}`, "Accept": "application/vnd.github+json", "User-Agent": "pr-sentry", "Content-Type": "application/json", "Content-Length": Buffer.byteLength(payload) },
    }, (res) => {
      let data = "";
      res.on("data", (c) => (data += c));
      res.on("end", () => (res.statusCode && res.statusCode < 300 ? resolve(data) : reject(new Error(`GitHub API ${res.statusCode}: ${data.slice(0, 200)}`))));
    });
    req.on("error", reject);
    req.write(payload);
    req.end();
  });
}

export async function postComment(token: string, repo: string, number: number, body: string): Promise<void> {
  await ghWrite(token, "POST", `/repos/${repo}/issues/${number}/comments`, { body });
}
export async function applyLabel(token: string, repo: string, number: number, label: string): Promise<void> {
  await ghWrite(token, "POST", `/repos/${repo}/issues/${number}/labels`, { labels: [label] });
}
