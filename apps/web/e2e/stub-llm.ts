import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";

export const STUB_PLAN = {
  summary: "Grow newsletter subscriptions through local SEO and email.",
  objectives: [
    { title: "More subscribers", kpis: [{ name: "New subscribers", target: "200" }] },
  ],
  channels: [
    { name: "Email", rationale: "Highest retention." },
    { name: "LinkedIn", rationale: "Where buyers read." },
  ],
  risks: [{ risk: "Supply delays", mitigation: "Buffer stock." }],
};

export const STUB_TASKS = {
  tasks: [
    {
      title: "Write the launch email",
      description: "Draft and schedule it.",
      priority: "p2",
      effort_hours: 3,
      suggested_role: "member",
      due_in_days: 5,
      depends_on: [],
    },
  ],
};

// The channel is one the plan names ("Email"), as the API requires.
export const STUB_CALENDAR = {
  items: [
    {
      day: 3,
      channel: "email",
      format: "newsletter",
      topic: "Launch week",
      target_keyword: "coffee",
      call_to_action: "Subscribe",
      funnel_stage: "awareness",
    },
    // A channel that can be written as content, for "Write this" on a calendar item.
    {
      day: 5,
      channel: "linkedin",
      format: "post",
      topic: "Roastery open day",
      target_keyword: "coffee",
      call_to_action: "Book a visit",
      funnel_stage: "consideration",
    },
  ],
};

// Content: a social post, and a blog post written in two calls (an outline, then the draft).
export const STUB_POST = {
  title: "Launch post",
  // Hostile markup, as a model might copy it from a document: it must only ever be text.
  body:
    "Fresh beans are here. <script>window.top.pwned = 1</script>" +
    '<img src=x onerror="window.top.pwned = 1"> Come and taste the difference #coffee',
  meta: { hashtags: ["#coffee"] },
  keywords: [],
};
export const STUB_OUTLINE = {
  title: "Cold brew at home",
  sections: [1, 2, 3].map((n) => ({ heading: `Step ${n}`, points: ["a point"] })),
};
export const STUB_BLOG = {
  title: "Cold brew at home",
  // Between 800 and 2000 words, as a blog draft must be.
  body: "## Step 1\n\n" + Array(900).fill("brew").join(" "),
  meta: { meta_description: "How to make cold brew." },
  keywords: ["cold brew"],
};

// SEO proposals for a blog post, and another version of a post (variations B to E).
export const STUB_SUGGESTIONS = {
  titles: ["Cold brew at home: a short guide"],
  meta_descriptions: ["Learn how to make cold brew at home with a few simple steps and the right grind."],
};
export const STUB_VARIANT = {
  title: "A bolder cold brew",
  body: "## A bold start\n\nCold brew changes your morning.",
  meta: { meta_description: "A bolder take on cold brew." },
  keywords: [],
};

export const STUB_USAGE = { prompt_tokens: 321, completion_tokens: 123 };

// A strategy is written in three model calls: the plan, then its tasks, then its calendar.
export const STAGES = 3;

type Chat = { messages: { role: string; content: string }[] };

/** The answer for whichever stage the prompt asks for. */
function answerFor(chat: Chat): unknown {
  const prompt = chat.messages.map((m) => m.content).join(" ");
  // Before the post branch below: a variation's prompt carries the platform's rules too.
  if (prompt.includes("Propose up to 3 titles")) return STUB_SUGGESTIONS;
  if (prompt.includes("Write another version of this")) return STUB_VARIANT;
  if (prompt.includes("Write 8 to 20 concrete tasks")) return STUB_TASKS;
  if (prompt.includes("Write a content calendar")) return STUB_CALENDAR;
  if (prompt.includes("Write an outline for a blog post")) return STUB_OUTLINE;
  if (prompt.includes("Write the blog post from the outline")) return STUB_BLOG;
  if (prompt.includes("post of at most")) return STUB_POST;
  return STUB_PLAN;
}

/**
 * A tiny OpenAI-compatible server so strategy generation runs through the real gateway
 * and provider adapter without a real key. `requests` collects every chat request body, and
 * a generation makes STAGES of them.
 */
export async function startStubLlm(): Promise<{
  baseUrl: string;
  requests: { messages: { role: string; content: string }[] }[];
  close: () => Promise<void>;
}> {
  const requests: { messages: { role: string; content: string }[] }[] = [];
  const server: Server = createServer((req, res) => {
    let raw = "";
    req.on("data", (c) => (raw += c));
    req.on("end", () => {
      res.setHeader("content-type", "application/json");
      if (req.method === "POST" && req.url === "/v1/chat/completions") {
        const chat: Chat = JSON.parse(raw);
        requests.push(chat);
        res.end(
          JSON.stringify({
            choices: [{ message: { content: JSON.stringify(answerFor(chat)) } }],
            usage: STUB_USAGE,
          }),
        );
      } else if (req.method === "GET" && req.url === "/v1/models") {
        res.end(JSON.stringify({ data: [{ id: "stub-model" }] }));
      } else {
        res.statusCode = 404;
        res.end("{}");
      }
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address() as AddressInfo;
  return {
    baseUrl: `http://127.0.0.1:${port}/v1`,
    requests,
    close: () => new Promise<void>((resolve) => server.close(() => resolve())),
  };
}
