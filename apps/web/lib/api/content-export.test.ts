import { downloadContent } from "@/lib/api/content-export";

const fetched: string[] = [];
let filename: string | null = "cold-brew.md";
vi.mock("@/lib/api/client", () => ({
  apiFetchText: async (path: string) => {
    fetched.push(path);
    return { text: "# Hi", filename };
  },
}));

const clicked: { href: string; download: string }[] = [];
const blobs: Blob[] = [];

beforeEach(() => {
  fetched.length = 0;
  clicked.length = 0;
  blobs.length = 0;
  filename = "cold-brew.md";
  vi.spyOn(URL, "createObjectURL").mockImplementation((blob) => {
    blobs.push(blob as Blob);
    return "blob:mock";
  });
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    clicked.push({ href: this.href, download: this.download });
  });
});
afterEach(() => vi.restoreAllMocks());

describe("downloadContent", () => {
  it("fetches the export and saves it under the name the API gave it", async () => {
    await downloadContent("ct1", "md");
    expect(fetched).toEqual(["/content/ct1/export?format=md"]);
    expect(clicked).toEqual([{ href: "blob:mock", download: "cold-brew.md" }]);
    expect(blobs[0].type).toBe("text/markdown;charset=utf-8");
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:mock");
  });

  it("saves HTML as an HTML file, and falls back to a plain name", async () => {
    filename = null;
    await downloadContent("ct1", "html");
    expect(fetched).toEqual(["/content/ct1/export?format=html"]);
    expect(clicked[0].download).toBe("content.html");
    expect(blobs[0].type).toBe("text/html;charset=utf-8");
  });
});
