/* Cammina workbench: the bridge between the workbench page and this server.

   The workbench page was written to call GitHub and Claude directly from the browser, with
   keys typed into it. When the server serves the page, it loads this script first. The
   script answers those same calls through the server instead, so:
   - no key is ever needed in, or sent from, the browser;
   - every read and save goes through the server's sign-in, save list and vault checks;
   - every Claude request goes through the server, to Amazon Bedrock.

   The workbench file itself does not change. Anything the bridge does not recognise is
   refused with a clear error, never sent to GitHub or Claude directly.
*/
(function () {
  "use strict";
  var realFetch = window.fetch.bind(window);
  var GH = "https://api.github.com/";
  var CLAUDE = "https://api.anthropic.com/v1/messages";
  var me = null;

  window.CAMMINA_SERVER = true;

  // The workbench reads its settings from this browser's storage when it starts. On the
  // server there are no keys to hold: placeholders tell the page it is connected, and the
  // real repository and branch come from the server.
  function seed(info) {
    try {
      localStorage.setItem("cam_ght", "held-by-server");
      localStorage.setItem("cam_api", "held-by-server");
      localStorage.setItem("cam_ghr", info.repo);
      localStorage.setItem("cam_ghb", info.branch);
      if (!localStorage.getItem("cam_rev")) localStorage.setItem("cam_rev", info.email);
    } catch (e) { /* storage blocked: the page will show its own message */ }
  }

  // Synchronous on purpose: the workbench reads storage as soon as it starts.
  try {
    var x = new XMLHttpRequest();
    x.open("GET", "/api/me", false);
    x.send();
    if (x.status === 200) { me = JSON.parse(x.responseText); seed(me); }
  } catch (e) { /* reported on the first call */ }

  function json(status, body) {
    return new Response(JSON.stringify(body), { status: status, headers: { "Content-Type": "application/json" } });
  }

  function b64(text) { return btoa(unescape(encodeURIComponent(text))); }
  function unb64(s) { return decodeURIComponent(escape(atob(String(s).replace(/\n/g, "")))); }

  function ghError(status, message) { return json(status, { message: message }); }

  async function server(url, init) {
    var r = await realFetch(url, Object.assign({ credentials: "same-origin" }, init || {}));
    var body = null;
    try { body = await r.json(); } catch (e) { body = {}; }
    return { ok: r.ok, status: r.status, body: body };
  }

  function problemsText(body) {
    var out = [body.error || "The save was refused."];
    ["problems", "conflicts", "refused"].forEach(function (k) {
      var group = body[k];
      if (!group) return;
      Object.keys(group).forEach(function (path) {
        var v = group[path];
        out.push(path + ": " + (Array.isArray(v) ? v.join("; ") : v));
      });
    });
    return out.join("\n");
  }

  // --- GitHub calls -------------------------------------------------------------------

  async function github(url, init) {
    var method = ((init && init.method) || "GET").toUpperCase();
    var headers = new Headers((init && init.headers) || {});
    var u = new URL(url);
    var parts = u.pathname.replace(/^\/+/, "").split("/");

    if (u.pathname === "/graphql" && method === "POST") return graphql(JSON.parse(init.body));
    if (parts[0] !== "repos" || parts.length < 3) return ghError(400, "The workbench server does not support this GitHub call: " + u.pathname);
    var rest = parts.slice(3);

    // GET /repos/{owner}/{repo}: the Admin tab's connection test
    if (rest.length === 0 && method === "GET") {
      var m = await server("/api/me");
      if (!m.ok) return ghError(m.status, m.body.error);
      return json(200, { full_name: m.body.repo, permissions: { pull: true, push: !!m.body.can_save } });
    }

    // GET /repos/{owner}/{repo}/commits/{branch}
    if (rest[0] === "commits" && method === "GET") {
      var h = await server("/api/vault/head");
      return h.ok ? json(200, { sha: h.body.commit }) : ghError(h.status, h.body.error);
    }

    // GET /repos/{owner}/{repo}/git/trees/{branch}?recursive=1
    if (rest[0] === "git" && rest[1] === "trees" && method === "GET") {
      var t = await server("/api/vault/tree");
      if (!t.ok) return ghError(t.status, t.body.error);
      return json(200, { sha: t.body.commit, truncated: false, tree: t.body.files.map(function (f) {
        return { path: f.path, type: "blob", sha: f.sha, mode: "100644" };
      }) });
    }

    if (rest[0] === "contents") {
      var path = decodeURIComponent(rest.slice(1).join("/"));
      if (method === "GET") return contentsGet(path, headers.get("Accept") || "");
      if (method === "PUT") return contentsPut(path, JSON.parse(init.body));
    }
    return ghError(400, "The workbench server does not support this GitHub call: " + method + " " + u.pathname);
  }

  async function contentsGet(path, accept) {
    var c = await server("/api/vault/contents?path=" + encodeURIComponent(path));
    if (c.status === 404) return ghError(404, "Not Found");
    if (!c.ok) return ghError(c.status, c.body.error);
    var b = c.body;
    if (b.type === "dir") {
      return json(200, b.entries.map(function (e) {
        return { name: e.name, path: e.path, sha: e.sha || null, type: e.type };
      }));
    }
    if (accept.indexOf("raw") !== -1) {
      return new Response(b.text, { status: 200, headers: { "Content-Type": "text/plain; charset=utf-8" } });
    }
    return json(200, { type: "file", name: b.path.split("/").pop(), path: b.path, sha: b.sha,
                       encoding: "base64", content: b64(b.text) });
  }

  async function contentsPut(path, body) {
    var file = { path: path, text: unb64(body.content || ""), expect: body.sha ? body.sha : "new" };
    var s = await server("/api/vault/save", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: body.message || "Save from the workbench", files: [file] })
    });
    if (!s.ok) return ghError(s.status, problemsText(s.body));
    var saved = (s.body.files || []).filter(function (f) { return f.path === path; })[0] || {};
    return json(s.body.commit ? 201 : 200, { content: { path: path, sha: saved.sha }, commit: { sha: s.body.commit } });
  }

  // The workbench's one GraphQL query: every file in a folder, with its text.
  async function graphql(req) {
    var expr = (req.variables && req.variables.e) || "";
    var folder = expr.indexOf(":") !== -1 ? expr.slice(expr.indexOf(":") + 1) : "";
    if (!/entries\s*\{\s*name\s+oid/.test(req.query || "") || !folder) {
      return json(200, { errors: [{ message: "The workbench server does not support this GitHub query." }] });
    }
    var l = await server("/api/vault/list?text=true&folder=" + encodeURIComponent(folder));
    if (!l.ok) return json(l.status, { errors: [{ message: l.body.error }] });
    return json(200, { data: { repository: { object: { entries: l.body.entries.map(function (e) {
      return { name: e.name, oid: e.sha || null, object: e.type === "file" ? { text: e.text } : null };
    }) } } } });
  }

  // --- Claude calls -------------------------------------------------------------------

  async function claude(init) {
    var r = await realFetch("/api/claude/messages", {
      method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: init.body
    });
    if (r.ok) return r;
    var body = {};
    try { body = await r.json(); } catch (e) { /* keep empty */ }
    return json(r.status, { type: "error", error: { type: "server_error", message: body.error || ("Claude " + r.status) } });
  }

  window.fetch = function (input, init) {
    var url = typeof input === "string" ? input : (input && input.url) || "";
    if (url.indexOf(GH) === 0) return github(url, init);
    if (url.indexOf(CLAUDE) === 0) return claude(init || {});
    return realFetch(input, init);
  };
})();
