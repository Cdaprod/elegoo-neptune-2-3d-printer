/* Isolated browser regression for busy preview recovery and 3MF plate identity. */
const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

async function main() {
  const root = path.resolve(__dirname, "../integrations/mks-wifi/src/mks_wifi_bridge/static");
  const server = http.createServer((req, res) => {
    const pathname = new URL(req.url, "http://localhost").pathname;
    const relative = pathname === "/" ? "hmi.html" : pathname.startsWith("/static/") ? pathname.slice(8) : "";
    const file = path.resolve(root, relative);
    if (!relative || !file.startsWith(root + path.sep) || !fs.existsSync(file)) {
      res.writeHead(404).end(); return;
    }
    res.setHeader("Content-Type", file.endsWith(".js") ? "text/javascript" :
      file.endsWith(".css") ? "text/css" : "text/html");
    fs.createReadStream(file).pipe(res);
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  let browser;
  try {
    browser = await chromium.launch({
      ...(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {}),
      headless: true, args: ["--no-sandbox", "--enable-unsafe-swiftshader", "--use-angle=swiftshader"]
    });
    const page = await browser.newPage({ viewport: { width: 1280, height: 400 } });
    const source = "a".repeat(64), plate = "b".repeat(64), gcode = "c".repeat(64);
    const job = {
      id: "job", intake_at: "2026-12-29T12:00:00Z",
      source: { sha256: source, filename: "Calibration.3mf", model_id: "model", model_name: "Calibration" },
      gcode: { sha256: gcode, filename: "Calibration.gcode" },
      profiles: { process: "Precision" }, estimates: {}, warnings: [], state: "archived_review_required"
    };
    let attempts = 0, multiPlate = false, secondPlateRequests = 0;
    const secondPlate = "d".repeat(64);
    const writes = [], plateThumbnails = [];
    page.on("request", req => {
      if (req.url().includes("/api/") && req.method() !== "GET") writes.push(req.method());
    });
    await page.route("**/api/**", async route => {
      const pathname = new URL(route.request().url()).pathname;
      let data = {};
      if (pathname === "/api/printbay/jobs") data = { items: [job] };
      else if (pathname === "/api/fabrication/reconciliation/" + source) {
        data = { filename: "Calibration.3mf", registered: true, project_processing: "registered", derivatives: {} };
      } else if (pathname === "/api/fabrication/reconciliation/" + gcode) {
        data = { filename: "Calibration.gcode", source_link: "recorded",
          derivatives: { toolpath: { resident: true, state: "complete" },
            toolpath_thumbnail: { resident: false, state: "pending" } } };
      }
      else if (pathname === "/api/fabrication/slicer-projects/" + source) {
        data = { plates: multiPlate ? [{ id: 1, sha256: plate }, { id: 2, sha256: secondPlate }] :
          [{ sha256: plate }], bodies: [], settings: {} };
      } else if (pathname === "/api/model-registry/artifacts/" + plate + "/geometry") {
        if (++attempts < 3) return route.fulfill({ status: 503, json: { detail: "Preview renderer is busy" } });
        data = { source: "derived_3mf_surface", surface_vertices: [0,0,0,10,0,0,0,10,0],
          bounds: [[0,0,0],[10,10,0]], stats: { rendered_triangles: 1 } };
      } else if (pathname === "/api/model-registry/artifacts/" + secondPlate + "/geometry") {
        secondPlateRequests++;
        data = { source: "derived_3mf_surface", surface_vertices: [0,0,0,10,0,0,0,10,0],
          bounds: [[0,0,0],[10,10,0]], stats: { rendered_triangles: 1 } };
      } else if (pathname === "/api/model-registry/artifacts/" + plate + "/thumbnail") {
        plateThumbnails.push(pathname);
        return route.fulfill({ status: 404, body: "" });
      }
      return route.fulfill({ status: 200, json: data });
    });
    await page.goto("http://127.0.0.1:" + server.address().port + "/");
    await page.evaluate(() => {
      const quick = document.querySelector("#gallery-quick");
      quick.value = "printbay"; quick.dispatchEvent(new Event("change", { bubbles: true }));
      document.querySelector('[data-go="models"]').click();
    });
    await page.locator("#models .model").first().click();
    await page.getByRole("button", { name: /Inspect source/ }).click();
    await page.locator("#model-viewer-host canvas").waitFor({ timeout: 20000 });
    const status = await page.locator("#inspector-status").textContent();
    await page.getByText("Artifact completeness · 1 display derivatives pending or unavailable").waitFor();
    if (attempts !== 3 || plateThumbnails.length || writes.length || !status.includes("3MF body surface")) {
      throw Error(JSON.stringify({ attempts, plateThumbnails, writes, status }));
    }
    multiPlate = true;
    await page.locator("#inspector-close").click();
    await page.locator("#models .model").first().click();
    await page.getByRole("button", { name: /Inspect source/ }).click();
    const plateSelect = page.getByLabel("Inspect build plate");
    await plateSelect.selectOption(secondPlate);
    await page.locator("#model-viewer-host canvas").waitFor({ timeout: 20000 });
    if (secondPlateRequests !== 1 || writes.length) throw Error("Explicit plate selection failed");
    console.log("Print Bay plate preview recovered from busy renderer without printer writes.");
  } finally {
    await browser?.close();
    server.close();
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
