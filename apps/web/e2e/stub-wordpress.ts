import { createServer, type IncomingMessage, type Server } from "node:http";
import type { AddressInfo } from "node:net";

export type StubPost = {
  id: number;
  slug: string;
  status: string;
  title: string;
  content: string;
  excerpt?: string;
  categories?: number[];
  meta?: Record<string, string>;
  link: string;
};

/** A WordPress that answers the few calls publishing makes, and keeps what it was sent. */
export async function startStubWordPress(user: string, password: string) {
  const posts: StubPost[] = [];
  const expected = `Basic ${Buffer.from(`${user}:${password}`).toString("base64")}`;
  let origin = "";

  const body = (req: IncomingMessage) =>
    new Promise<Record<string, unknown>>((resolve) => {
      let raw = "";
      req.on("data", (c) => (raw += c));
      req.on("end", () => resolve(raw ? JSON.parse(raw) : {}));
    });

  const server: Server = createServer(async (req, res) => {
    const url = new URL(req.url ?? "/", "http://stub");
    const send = (status: number, data: unknown) => {
      res.writeHead(status, { "content-type": "application/json" });
      res.end(JSON.stringify(data));
    };
    if (req.headers.authorization !== expected) return send(401, { code: "rest_forbidden" });
    const path = url.pathname;
    if (req.method === "GET" && path === "/wp-json/wp/v2/users/me")
      return send(200, { id: 1, capabilities: { edit_posts: true, publish_posts: true } });
    if (req.method === "GET" && path === "/wp-json/wp/v2/categories")
      return send(200, [{ id: 1, name: "News" }, { id: 4, name: "Tips" }]);
    if (req.method === "GET" && path === "/wp-json/wp/v2/posts")
      return send(200, posts.filter((p) => p.slug === url.searchParams.get("slug")));
    const write = /^\/wp-json\/wp\/v2\/posts(?:\/(\d+))?$/.exec(path);
    if (req.method === "POST" && write) {
      const sent = (await body(req)) as Partial<StubPost>;
      if (sent.meta) return send(400, { code: "rest_invalid_param" }); // no SEO plugin here
      const existing = write[1] ? posts.find((p) => p.id === Number(write[1])) : undefined;
      if (existing) {
        Object.assign(existing, sent);
        return send(200, existing);
      }
      const post = {
        id: 100 + posts.length, link: `${origin}/${sent.slug}/`, ...sent,
      } as StubPost;
      posts.push(post);
      return send(201, post);
    }
    return send(404, { code: "rest_no_route" });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  origin = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  return {
    origin,
    posts,
    stop: () => new Promise<void>((resolve) => server.close(() => resolve())),
  };
}
