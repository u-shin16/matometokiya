/* デザイン確認用のプレビュー（手元専用）。
   DESIGN_PREVIEW=1 で手元のサーバーを起動し、localhost から開いたときだけ読み込まれる。
   本物のFirebaseの代わりに、ログイン済みの偽ユーザーと、ブラウザの中だけにあるデータを使う。
   本番のメモ・アカウントには一切つながらない。データは localStorage に保存され、
   「?reset=1」を付けて開くとサンプルに戻る。 */
(function () {
  "use strict";
  const KEY = "matome-preview-store-v1";
  if (new URLSearchParams(location.search).has("reset")) localStorage.removeItem(KEY);

  const UID = "preview-user";
  const now = Date.now();
  const iso = (minAgo) => new Date(now - minAgo * 60000).toISOString();

  function seed() {
    const s = {};
    const put = (path, data) => { s[path] = data; };
    put(`users/${UID}`, { display_name: "ゆーしん", created_at: iso(60 * 24 * 40) });
    const notes = [
      ["n1", null, "今週やること", "<p>今週中に片づけること。</p>", 1, 60 * 30],
      ["n1a", "n1", "買い出し", "<p>牛乳、卵、洗剤</p>", 1, 60 * 20],
      ["n1b", "n1", "役所の手続き", "<p>住民票を2通。</p>", 2, 60 * 50, true],
      ["n2", null, "旅行の計画", "<p>3月の連休に2泊3日。行き先は京都で決まり。<mark>宿は1月中に押さえる。</mark></p><h2>決めること</h2><p>日程を決める</p><p>宿を3つまで絞る</p><p>新幹線の時間を調べる</p><h3>メモ</h3><p>朝は混む前に動く。喫茶店は2軒まで。</p>", 2, 5],
      ["n2a", "n2", "行きたい場所", "<p>清水寺、哲学の道、鴨川</p>", 1, 60 * 3],
      ["n2a1", "n2a", "京都の喫茶店", "<p>朝7時から開いている店を探す。</p>", 1, 60 * 4],
      ["n2b", "n2", "持ち物", "<p>充電器、折りたたみ傘、歩きやすい靴</p>", 2, 60 * 26],
      ["n2c", "n2", "予算", "<p>1人 4万円まで。</p>", 3, 60 * 30],
      ["n3", null, "アプリのアイデア", "<p>関西弁で、ひとことで分かる名前にする。</p>", 3, 60 * 24 * 9],
      ["n3a", "n3", "名前の候補", "<p>まとめときや、はよおきんかい、返事きたで</p>", 1, 60 * 24 * 9],
      ["n4", null, "読みたい本", "<p>年末までに3冊。</p>", 4, 60 * 24 * 12],
    ];
    for (const [id, parent, title, content, order, minAgo, checked] of notes) {
      put(`users/${UID}/notes/${id}`, {
        id, parent_id: parent, title, content, order,
        created_at: iso(minAgo + 60 * 24 * 30), updated_at: iso(minAgo),
        source_file: null, media: [], pinned: false, checked: !!checked, checked_at: checked ? iso(minAgo) : null,
      });
    }
    const mm = (id, parent, title, order, x, y, fill) => ({ id, parent_id: parent, title, order, x, y, collapsed: false, fill_color: fill || null, border_color: null, link_color: null, memo: "" });
    put(`users/${UID}/mindmaps/m1`, {
      id: "m1", title: "京都旅行", created_at: iso(60 * 24 * 3), updated_at: iso(10), selected_node_id: "r",
      source_note_id: null, source_note_title: "", source_node_id: null, sync_enabled: false, notes_synced_at: null,
      nodes: [
        mm("r", null, "京都旅行", 1000, null, null),
        mm("a", "r", "行きたい場所", 1000, null, null),
        mm("a1", "a", "清水寺", 1000, null, null, "#f9c2d9"),
        mm("a2", "a", "哲学の道", 2000, null, null, "#f9c2d9"),
        mm("b", "r", "持ち物", 2000, null, null),
        mm("b1", "b", "充電器", 1000, null, null, "#a9d3ee"),
        mm("b2", "b", "折りたたみ傘", 2000, null, null, "#a9d3ee"),
        mm("c", "r", "予算", 3000, null, null),
        mm("c1", "c", "1人 4万円", 1000, null, null, "#b9e0a5"),
        mm("d", "r", "決めること", 4000, null, null),
      ],
    });
    put(`users/${UID}/todos/t1`, { id: "t1", text: "宿を予約する", done: false, note_id: "n2", created_at: iso(30) });
    put(`users/${UID}/todos/t2`, { id: "t2", text: "新幹線を調べる", done: false, note_id: "n2", created_at: iso(20) });
    put(`users/${UID}/quick_memos/q1`, { id: "q1", title: "電話する", content: "<p>歯医者に予約の電話</p>", created_at: iso(90), updated_at: iso(90) });
    return s;
  }

  let store;
  try { store = JSON.parse(localStorage.getItem(KEY) || "null"); } catch (e) { store = null; }
  if (!store) store = seed();
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(store)); } catch (e) { /* 容量超過は無視 */ } };
  save();

  // ---------- 値の特別扱い（serverTimestamp など） ----------
  class Timestamp {
    constructor(ms) { this._ms = ms; this.seconds = Math.floor(ms / 1000); this.nanoseconds = 0; }
    toDate() { return new Date(this._ms); }
    toMillis() { return this._ms; }
    static now() { return new Timestamp(Date.now()); }
    static fromDate(d) { return new Timestamp(d.getTime()); }
    static fromMillis(ms) { return new Timestamp(ms); }
  }
  const SENT = "__previewSentinel";
  const FieldValue = {
    serverTimestamp: () => ({ [SENT]: "ts" }),
    delete: () => ({ [SENT]: "del" }),
    arrayUnion: (...v) => ({ [SENT]: "union", v }),
    arrayRemove: (...v) => ({ [SENT]: "remove", v }),
    increment: (n) => ({ [SENT]: "inc", n }),
  };
  function resolve(prev, val) {
    if (val && typeof val === "object" && val[SENT]) {
      const k = val[SENT];
      if (k === "ts") return new Date().toISOString();
      if (k === "union") { const a = Array.isArray(prev) ? prev.slice() : []; val.v.forEach(x => { if (!a.includes(x)) a.push(x); }); return a; }
      if (k === "remove") return (Array.isArray(prev) ? prev : []).filter(x => !val.v.includes(x));
      if (k === "inc") return (typeof prev === "number" ? prev : 0) + val.n;
    }
    if (val instanceof Timestamp) return val.toDate().toISOString();
    if (val instanceof Date) return val.toISOString();
    return val;
  }
  function applyFields(target, data, merge) {
    const out = merge ? { ...(target || {}) } : {};
    for (const [key, val] of Object.entries(data || {})) {
      const parts = key.split(".");
      let obj = out;
      for (let i = 0; i < parts.length - 1; i++) { obj[parts[i]] = { ...(obj[parts[i]] || {}) }; obj = obj[parts[i]]; }
      const last = parts[parts.length - 1];
      if (val && typeof val === "object" && val[SENT] === "del") { delete obj[last]; continue; }
      if (val && typeof val === "object" && !Array.isArray(val) && !val[SENT] && !(val instanceof Timestamp) && !(val instanceof Date) && merge && obj[last] && typeof obj[last] === "object") {
        obj[last] = applyFields(obj[last], val, true);
      } else {
        obj[last] = resolve(obj[last], val);
      }
    }
    return out;
  }
  const clone = (v) => (v === undefined ? undefined : JSON.parse(JSON.stringify(v)));

  // ---------- 変更の通知 ----------
  const listeners = new Set();
  function notify() { save(); for (const l of [...listeners]) { try { l(); } catch (e) { console.error(e); } } }

  // ---------- スナップショット ----------
  function docSnap(path) {
    const data = store[path];
    const id = path.split("/").pop();
    return { id, exists: data !== undefined, ref: new DocRef(path), data: () => clone(data), get: (f) => (data ? data[f] : undefined), metadata: { hasPendingWrites: false, fromCache: false } };
  }
  function querySnap(docs) {
    return { docs, size: docs.length, empty: docs.length === 0, forEach: (fn) => docs.forEach(fn), docChanges: () => docs.map(d => ({ type: "added", doc: d })), metadata: { hasPendingWrites: false, fromCache: false } };
  }

  class Query {
    constructor(path, filters = [], orders = [], lim = null) { this._path = path; this._f = filters; this._o = orders; this._l = lim; }
    where(field, op, value) { return new Query(this._path, [...this._f, [field, op, value]], this._o, this._l); }
    orderBy(field, dir = "asc") { return new Query(this._path, this._f, [...this._o, [field, dir]], this._l); }
    limit(n) { return new Query(this._path, this._f, this._o, n); }
    startAfter() { return this; }
    _docs() {
      const depth = this._path.split("/").length + 1;
      let paths = Object.keys(store).filter(p => p.startsWith(this._path + "/") && p.split("/").length === depth);
      let docs = paths.map(docSnap);
      for (const [field, op, value] of this._f) {
        docs = docs.filter(d => {
          const v = field === "__name__" ? d.id : d.data()?.[field];
          switch (op) {
            case "==": return v === value; case "!=": return v !== value;
            case "<": return v < value; case "<=": return v <= value; case ">": return v > value; case ">=": return v >= value;
            case "in": return value.includes(v); case "not-in": return !value.includes(v);
            case "array-contains": return Array.isArray(v) && v.includes(value);
            case "array-contains-any": return Array.isArray(v) && v.some(x => value.includes(x));
            default: return true;
          }
        });
      }
      for (const [field, dir] of [...this._o].reverse()) {
        docs.sort((a, b) => { const x = a.data()?.[field], y = b.data()?.[field]; const r = x < y ? -1 : x > y ? 1 : 0; return dir === "desc" ? -r : r; });
      }
      if (this._l != null) docs = docs.slice(0, this._l);
      return docs;
    }
    async get() { return querySnap(this._docs()); }
    onSnapshot(a, b) {
      const next = typeof a === "function" ? a : (a && a.next) || (() => {});
      const run = () => next(querySnap(this._docs()));
      listeners.add(run); setTimeout(run, 0);
      return () => listeners.delete(run);
    }
  }
  class CollectionRef extends Query {
    constructor(path) { super(path); this.path = path; this.id = path.split("/").pop(); }
    doc(id) { return new DocRef(`${this.path}/${id || Math.random().toString(36).slice(2, 12)}`); }
    async add(data) { const ref = this.doc(); await ref.set(data); return ref; }
  }
  class DocRef {
    constructor(path) { this.path = path; this.id = path.split("/").pop(); }
    get parent() { return new CollectionRef(this.path.split("/").slice(0, -1).join("/")); }
    collection(name) { return new CollectionRef(`${this.path}/${name}`); }
    async get() { return docSnap(this.path); }
    async set(data, opts) { store[this.path] = applyFields(store[this.path], data, !!(opts && (opts.merge || opts.mergeFields))); notify(); }
    async update(a, b) { const data = typeof a === "string" ? { [a]: b } : a; store[this.path] = applyFields(store[this.path] || {}, data, true); notify(); }
    async delete() { delete store[this.path]; notify(); }
    onSnapshot(a) {
      const next = typeof a === "function" ? a : (a && a.next) || (() => {});
      const run = () => next(docSnap(this.path));
      listeners.add(run); setTimeout(run, 0);
      return () => listeners.delete(run);
    }
    isEqual(o) { return o && o.path === this.path; }
  }
  function batch() {
    const ops = [];
    return {
      set(ref, d, o) { ops.push(() => ref.set(d, o)); return this; },
      update(ref, a, b) { ops.push(() => ref.update(a, b)); return this; },
      delete(ref) { ops.push(() => ref.delete()); return this; },
      async commit() { for (const op of ops) await op(); },
    };
  }
  const db = {
    collection: (p) => new CollectionRef(p),
    doc: (p) => new DocRef(p),
    batch,
    async runTransaction(fn) {
      return fn({ get: (r) => r.get(), set: (r, d, o) => r.set(d, o), update: (r, a, b) => r.update(a, b), delete: (r) => r.delete() });
    },
    enablePersistence: async () => {},
    settings: () => {},
  };

  // ---------- ログイン（いつもログイン済み） ----------
  const user = {
    uid: UID, email: "preview@example.com", emailVerified: true, displayName: "ゆーしん",
    photoURL: null, isAnonymous: false,
    providerData: [{ providerId: "google.com", email: "preview@example.com" }],
    metadata: { creationTime: iso(60 * 24 * 40), lastSignInTime: iso(5) },
    reload: async () => {}, getIdToken: async () => "preview-token",
    updateProfile: async (p) => { Object.assign(user, p); },
    sendEmailVerification: async () => {}, delete: async () => {},
    linkWithCredential: async () => ({ user }), reauthenticateWithCredential: async () => ({ user }),
    reauthenticateWithPopup: async () => ({ user }),
  };
  const authListeners = [];
  const authObj = {
    currentUser: user,
    onAuthStateChanged(cb) { authListeners.push(cb); setTimeout(() => cb(authObj.currentUser), 0); return () => {}; },
    setPersistence: async () => {}, useDeviceLanguage() {}, languageCode: "ja",
    async signOut() { alert("プレビューではログアウトできません（見た目の確認用）"); },
    signInWithPopup: async () => ({ user }), signInWithRedirect: async () => {}, getRedirectResult: async () => ({ user: null }),
    signInWithEmailAndPassword: async () => ({ user }), createUserWithEmailAndPassword: async () => ({ user }),
    sendPasswordResetEmail: async () => {}, applyActionCode: async () => {},
  };
  function GoogleAuthProvider() { this.addScope = () => {}; this.setCustomParameters = () => {}; }
  GoogleAuthProvider.credentialFromError = () => null;
  GoogleAuthProvider.credential = () => ({});
  const auth = () => authObj;
  auth.GoogleAuthProvider = GoogleAuthProvider;
  auth.EmailAuthProvider = { credential: () => ({}) };
  auth.Auth = { Persistence: { LOCAL: "local", SESSION: "session", NONE: "none" } };

  const firestore = () => db;
  firestore.FieldValue = FieldValue;
  firestore.Timestamp = Timestamp;
  firestore.FieldPath = { documentId: () => "__name__" };

  const storage = () => ({
    ref: (p = "") => {
      const r = {
        child: (c) => storage().ref(`${p}/${c}`),
        put: async () => ({ ref: r }), putString: async () => ({ ref: r }),
        getDownloadURL: async () => "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
        delete: async () => {}, listAll: async () => ({ items: [], prefixes: [] }),
      };
      return r;
    },
  });

  window.firebase = { initializeApp: () => ({}), apps: [{}], auth, firestore, storage, app: () => ({}) };

  // ---------- サーバーのAPI（ログインが要るもの）は、それらしい返事を返す ----------
  const realFetch = window.fetch.bind(window);
  const json = (obj, status = 200) => Promise.resolve(new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json" } }));
  window.fetch = (input, init) => {
    const url = typeof input === "string" ? input : input.url;
    const path = new URL(url, location.href).pathname;
    if (path === "/api/v1/billing/status") {
      // ?plan=pro を付けて開くと有料プランとして試せる（既定は無料プラン）
      const plan = new URLSearchParams(location.search).get("plan") === "pro" ? "pro" : "free";
      return json({ enabled: true, plan, operator: false, cancel_at_period_end: false, current_period_end: null, has_customer: false, price_yen: 300, free_ai_limit: 3, pro_ai_limit: 100,
        free_limits: { notes: 100, mindmaps: 1, quick_memos: 5, history_days: 3, ai_assistant: 3, ai_generate: 1 } });
    }
    if (path === "/api/v1/claude-connect/status") return json({ connected: false, connections: [], mcp_connected_at: null, include_locked: false });
    if (path.startsWith("/api/v1/billing/")) return json({ error: "プレビューでは支払い画面は開きません。" }, 400);
    if (path.startsWith("/api/")) return json({ error: "プレビューではAI・連携などのサーバー機能は動きません（見た目の確認用）。" }, 400);
    return realFetch(input, init);
  };

  window.firebaseConfig = { apiKey: "preview", projectId: "preview" };
  window.MATOME_DESIGN_PREVIEW = true;
})();
