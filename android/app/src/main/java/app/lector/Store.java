package app.lector;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.net.Uri;
import android.os.Environment;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import org.json.JSONTokener;

import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.HashMap;
import java.util.Iterator;
import java.util.Locale;
import java.util.Map;
import java.util.TimeZone;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * The phone's stand-in for Lector's Python server: the same /api/... answers, from two databases.
 *   content.db  the library, as the PC exports it to Documents/Lector (read-only here)
 *   user.db     what you do on the phone: saved words, marks, reading places, settings
 * Your data syncs with the PC through Documents/Lector/phone.json (ours) and pc.json (the PC's); see app/phone.py.
 */
public class Store {
    static final String[] VOCAB_COLS = {"uid", "book_id", "lang", "word", "lemma", "info", "context", "added", "updated", "deleted"};
    static final String[] MARK_COLS = {"uid", "book_id", "chapter_id", "kind", "sp", "si", "ep", "ei", "color", "note", "quote", "created", "updated", "deleted"};
    static final String VERSION = "phone 1.0";

    final Context ctx;
    final SQLiteDatabase user;
    final Dict dict;
    SQLiteDatabase content;
    long contentStamp = -1;
    volatile boolean dirty;
    final android.os.Handler bg;
    final Runnable push = this::writePhoneJson;
    final Runnable poll = new Runnable() {
        public void run() {
            refresh();
            bg.postDelayed(this, 60_000);
        }
    };

    Store(Context ctx) {
        this.ctx = ctx;
        user = SQLiteDatabase.openOrCreateDatabase(new File(ctx.getFilesDir(), "user.db"), null);
        user.execSQL("CREATE TABLE IF NOT EXISTS vocab(id INTEGER PRIMARY KEY, uid TEXT UNIQUE, book_id INTEGER, lang TEXT, " +
                "word TEXT, lemma TEXT, info TEXT, context TEXT, added TEXT, updated INTEGER, deleted INTEGER DEFAULT 0)");
        user.execSQL("CREATE TABLE IF NOT EXISTS marks(id INTEGER PRIMARY KEY, uid TEXT UNIQUE, book_id INTEGER, chapter_id INTEGER, " +
                "kind TEXT, sp INTEGER, si INTEGER, ep INTEGER, ei INTEGER, color TEXT, note TEXT DEFAULT '', quote TEXT DEFAULT '', " +
                "created TEXT, updated INTEGER, deleted INTEGER DEFAULT 0)");
        user.execSQL("CREATE TABLE IF NOT EXISTS pos(book_id INTEGER PRIMARY KEY, chapter INTEGER, seg INTEGER, at INTEGER, opened INTEGER)");
        user.execSQL("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)");
        user.execSQL("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)");
        dict = new Dict(ctx);
        android.os.HandlerThread t = new android.os.HandlerThread("lector-sync");
        t.start();
        bg = new android.os.Handler(t.getLooper());
        bg.postDelayed(poll, 60_000);
    }

    // ---------- files ----------

    static File folder() {
        return new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOCUMENTS), "Lector");
    }

    static long now() { return System.currentTimeMillis(); }

    static String stamp() {
        SimpleDateFormat f = new SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.ROOT);
        f.setTimeZone(TimeZone.getTimeZone("UTC"));
        return f.format(new Date());
    }

    /** Reopen the library if the PC sent a new one; take in the PC's changes. True if anything changed. */
    synchronized boolean refresh() {
        boolean changed = openContent();
        try {
            changed |= mergePc() > 0;
        } catch (Exception ignored) {
        }
        if (dirty) writePhoneJson();
        return changed;
    }

    /** The newest of name.ext and name-<time>.ext in Documents/Lector. The PC never overwrites or deletes there
     *  (Cross Device passes only new files), so it adds a new copy each time and the phone tidies up. */
    static File newest(String name, String ext) {
        File best = null;
        long bestAt = -1;
        File[] all = folder().listFiles();
        if (all == null) return null;
        for (File f : all) {
            String n = f.getName();
            if (ext.equals(".db") && !complete(f)) continue;   // still arriving from the PC: keep the old one
            long at;
            if (n.equals(name + ext)) at = f.lastModified();
            else if (n.startsWith(name + "-") && n.endsWith(ext)) {
                try { at = Long.parseLong(n.substring(name.length() + 1, n.length() - ext.length())); }
                catch (NumberFormatException e) { continue; }
            } else continue;
            if (at > bestAt) { best = f; bestAt = at; }
        }
        return best;
    }

    /** A whole SQLite file: its header says how many pages it has (the PC's copies are vacuumed, so it's exact).
     *  Cross Device copies big files over several minutes; a partial one must not replace the library in use. */
    static boolean complete(File f) {
        try (java.io.RandomAccessFile r = new java.io.RandomAccessFile(f, "r")) {
            if (r.length() < 100) return false;
            byte[] h = new byte[100];
            r.readFully(h);
            if (!new String(h, 0, 15, StandardCharsets.US_ASCII).equals("SQLite format 3")) return false;
            int ps = ((h[16] & 0xff) << 8) | (h[17] & 0xff);
            long pageSize = ps == 1 ? 65536 : ps;
            long pages = ((long) (h[28] & 0xff) << 24) | ((h[29] & 0xff) << 16) | ((h[30] & 0xff) << 8) | (h[31] & 0xff);
            return pages > 0 && r.length() >= pageSize * pages;
        } catch (Exception e) {
            return false;
        }
    }

    /** Remove older copies (and leftovers of earlier versions) once the newest one is in use. */
    static void tidy(String name, String ext, File keep) {
        File[] all = folder().listFiles();
        if (all == null) return;
        for (File f : all) {
            String n = f.getName();
            boolean ours = n.equals(name + ext) || (n.startsWith(name + "-") && n.endsWith(ext))
                    || n.equals(name + ext + ".part") || n.equals("probe.txt");
            if (ext.equals(".db") && n.startsWith(name + "-") && !complete(f)) continue;   // a newer one still arriving
            if (ours && (keep == null || !f.equals(keep))) f.delete();
        }
    }

    synchronized boolean openContent() {
        File f = newest("content", ".db");
        long st = f != null ? f.lastModified() ^ f.length() ^ f.getName().hashCode() : 0;
        if (st == contentStamp && (content != null || st == 0)) return false;
        if (content != null) { content.close(); content = null; }
        contentStamp = st;
        if (st == 0 || !Environment.isExternalStorageManager()) return true;
        android.media.MediaScannerConnection.scanFile(ctx, new String[]{f.getPath()}, null, null);
        try {
            content = SQLiteDatabase.openDatabase(f.getPath(), null,
                    SQLiteDatabase.OPEN_READONLY | SQLiteDatabase.NO_LOCALIZED_COLLATORS);
            content.rawQuery("SELECT COUNT(*) FROM books", null).close();   // a copy still arriving fails here
            tidy("content", ".db", f);
        } catch (Exception e) {
            if (content != null) content.close();
            content = null;
            contentStamp = -1;   // try again next time
        }
        return true;
    }

    // ---------- requests ----------

    static class Fail extends Exception {
        final int status;
        Fail(int status, String msg) { super(msg); this.status = status; }
    }

    synchronized String handle(String method, String path, String body) {
        try {
            Object out = route(method, Uri.parse("http://x" + path), body == null || body.equals("null") ? null : body);
            if (dirty) {   // tell the PC a moment later, once a burst of changes is over
                bg.removeCallbacks(push);
                bg.postDelayed(push, 2500);
            }
            return "{\"status\":200,\"body\":" + (out instanceof String ? out : JSONObject.wrap(out)) + "}";
        } catch (Fail e) {
            return error(e.status, e.getMessage());
        } catch (Exception e) {
            return error(500, e.toString());
        }
    }

    static String error(int status, String msg) {
        try {
            return new JSONObject().put("status", status).put("body", new JSONObject().put("detail", msg)).toString();
        } catch (JSONException e) {
            return "{\"status\":500,\"body\":{}}";
        }
    }

    Matcher m;

    boolean is(String path, String regex) {
        m = Pattern.compile(regex).matcher(path);
        return m.matches();
    }

    int arg(int n) { return Integer.parseInt(m.group(n)); }

    Object route(String method, Uri u, String body) throws Exception {
        String p = u.getPath();
        JSONObject b = body == null ? new JSONObject() : new JSONObject(body);
        if (content == null) openContent();
        switch (method) {
            case "GET":
                if (p.equals("/api/settings")) return settings();
                if (p.equals("/api/books")) return books();
                if (is(p, "/api/books/(\\d+)")) return book(arg(1));
                if (is(p, "/api/books/(\\d+)/marks")) return marks(arg(1));
                if (is(p, "/api/chapters/(\\d+)")) return chapter(arg(1));
                if (p.equals("/api/lookup")) {
                    String lang = u.getQueryParameter("lang");
                    return lang == null || lang.equals("de") ? dict.lookup(u.getQueryParameter("w"), 3) : new JSONArray();
                }
                if (p.equals("/api/vocab")) return vocab();
                if (p.equals("/api/phone")) return phoneStatus();
                break;
            case "POST":
                if (p.equals("/api/settings")) { saveSettings(b); return settings(); }
                if (is(p, "/api/books/(\\d+)/position")) return position(arg(1), b);
                if (is(p, "/api/chapters/(\\d+)/chunks/(\\d+)"))
                    throw new Fail(400, "This passage isn't prepared yet. Prepare it in Lector on your PC; it comes over with the next library you send.");
                if (p.equals("/api/ask")) throw new Fail(400, "Asking Claude works in Lector on your PC.");
                if (p.equals("/api/vocab")) return addWord(b);
                if (p.equals("/api/marks")) return addMark(b);
                if (p.equals("/api/sync")) { boolean ch = refresh(); writePhoneJson(); return phoneStatus().put("changed", ch); }
                break;
            case "PATCH":
                if (is(p, "/api/marks/(\\d+)")) return editMark(arg(1), b);
                break;
            case "DELETE":
                if (is(p, "/api/vocab/(\\d+)")) return softDelete("vocab", arg(1));
                if (is(p, "/api/marks/(\\d+)")) return softDelete("marks", arg(1));
                break;
        }
        throw new Fail(404, "Not available on the phone");
    }

    // ---------- helpers ----------

    static JSONObject row(Cursor c) throws JSONException {
        JSONObject o = new JSONObject();
        for (int i = 0; i < c.getColumnCount(); i++) {
            String k = c.getColumnName(i);
            switch (c.getType(i)) {
                case Cursor.FIELD_TYPE_NULL: o.put(k, JSONObject.NULL); break;
                case Cursor.FIELD_TYPE_INTEGER: o.put(k, c.getLong(i)); break;
                case Cursor.FIELD_TYPE_FLOAT: o.put(k, c.getDouble(i)); break;
                default: o.put(k, c.getString(i));
            }
        }
        return o;
    }

    static JSONArray rows(SQLiteDatabase db, String sql, Object... args) throws JSONException {
        JSONArray a = new JSONArray();
        if (db == null) return a;
        try (Cursor c = db.rawQuery(sql, strs(args))) {
            while (c.moveToNext()) a.put(row(c));
        }
        return a;
    }

    static JSONObject one(SQLiteDatabase db, String sql, Object... args) throws JSONException {
        if (db == null) return null;
        try (Cursor c = db.rawQuery(sql, strs(args))) {
            return c.moveToFirst() ? row(c) : null;
        }
    }

    static String[] strs(Object[] args) {
        String[] s = new String[args.length];
        for (int i = 0; i < args.length; i++) s[i] = String.valueOf(args[i]);
        return s;
    }

    static Object parse(String json) {
        try {
            return new JSONTokener(json).nextValue();
        } catch (Exception e) {
            return JSONObject.NULL;
        }
    }

    // ---------- settings ----------

    JSONObject settings() throws JSONException {
        JSONObject s = new JSONObject().put("quality", "fast").put("case_colors", true).put("translations", false)
                .put("font_size", 19).put("theme", "paper").put("lookahead", 2);
        try (Cursor c = user.rawQuery("SELECT key, value FROM settings", null)) {
            while (c.moveToNext()) s.put(c.getString(0), parse(c.getString(1)));
        }
        return s.put("has_key", false).put("key_hint", "").put("version", VERSION).put("mobile", true)
                .put("spent", new JSONObject().put("total", 0).put("month", 0));
    }

    void saveSettings(JSONObject b) throws JSONException {
        for (Iterator<String> it = b.keys(); it.hasNext(); ) {
            String k = it.next();
            if (k.equals("api_key")) continue;
            ContentValues v = new ContentValues();
            v.put("key", k);
            v.put("value", JSONObject.wrap(b.get(k)).toString());
            user.insertWithOnConflict("settings", null, v, SQLiteDatabase.CONFLICT_REPLACE);
        }
    }

    // ---------- library ----------

    Map<Long, long[]> positions() {
        Map<Long, long[]> out = new HashMap<>();
        try (Cursor c = user.rawQuery("SELECT book_id, chapter, seg, opened FROM pos", null)) {
            while (c.moveToNext()) out.put(c.getLong(0), new long[]{c.getLong(1), c.getLong(2), c.getLong(3)});
        }
        return out;
    }

    JSONArray books() throws JSONException {
        JSONArray all = rows(content, "SELECT * FROM books ORDER BY added DESC");
        Map<Long, long[]> pos = positions();
        java.util.List<JSONObject> list = new java.util.ArrayList<>();
        for (int i = 0; i < all.length(); i++) list.add(all.getJSONObject(i));
        list.sort((a, b) -> Long.compare(opened(pos, b), opened(pos, a)));
        return new JSONArray(list);
    }

    static long opened(Map<Long, long[]> pos, JSONObject b) {
        long[] p = pos.get(b.optLong("id"));
        return p == null ? 0 : p[2];
    }

    JSONObject book(int id) throws Exception {
        JSONObject b = one(content, "SELECT * FROM books WHERE id=?", id);
        if (b == null) throw new Fail(404, "No such book");
        b.put("chapters", rows(content, "SELECT id, idx, title, intro, lines, analyzed FROM chapters WHERE book_id=? ORDER BY idx", id));
        long[] p = positions().get((long) id);
        b.put("pos_chapter", p == null ? 0 : p[0]).put("pos_seg", p == null ? 0 : p[1]);
        user.execSQL("INSERT INTO pos(book_id, chapter, seg, at, opened) VALUES(?,0,0,0,?) " +
                "ON CONFLICT(book_id) DO UPDATE SET opened=excluded.opened", new Object[]{id, now()});
        return b;
    }

    JSONObject position(int id, JSONObject b) {
        long t = now();
        user.execSQL("INSERT INTO pos(book_id, chapter, seg, at, opened) VALUES(?,?,?,?,?) " +
                        "ON CONFLICT(book_id) DO UPDATE SET chapter=excluded.chapter, seg=excluded.seg, at=excluded.at, opened=excluded.opened",
                new Object[]{id, b.optInt("chapter"), b.optInt("seg"), t, t});
        dirty = true;
        return ok();
    }

    static JSONObject ok() {
        try { return new JSONObject().put("ok", true); } catch (JSONException e) { return new JSONObject(); }
    }

    /** One chapter, built as text: the lines are stored already split into words. */
    String chapter(int id) throws Exception {
        JSONObject ch = one(content, "SELECT c.id, c.book_id, c.idx, c.title, c.intro, c.chunks, b.kind, b.lang " +
                "FROM chapters c JOIN books b ON b.id=c.book_id WHERE c.id=?", id);
        if (ch == null) throw new Fail(404, "No such chapter");
        StringBuilder s = new StringBuilder(1 << 16);
        s.append("{\"id\":").append(id).append(",\"book_id\":").append(ch.getLong("book_id"))
                .append(",\"idx\":").append(ch.getLong("idx"))
                .append(",\"title\":").append(JSONObject.quote(ch.optString("title")))
                .append(",\"intro\":").append(JSONObject.quote(ch.optString("intro")))
                .append(",\"kind\":").append(JSONObject.quote(ch.optString("kind")))
                .append(",\"lang\":").append(JSONObject.quote(ch.optString("lang")))
                .append(",\"chunks\":").append(ch.optString("chunks", "[]"))
                .append(",\"segs\":[");
        try (Cursor c = content.rawQuery("SELECT id, idx, para, tok FROM segs WHERE chapter_id=? ORDER BY idx", new String[]{"" + id})) {
            boolean first = true;
            while (c.moveToNext()) {
                if (!first) s.append(',');
                first = false;
                s.append("{\"id\":").append(c.getLong(0)).append(",\"idx\":").append(c.getLong(1))
                        .append(",\"para\":").append(c.getLong(2)).append(",\"tokens\":").append(c.getString(3)).append('}');
            }
        }
        s.append("],\"analysis\":{");
        try (Cursor c = content.rawQuery("SELECT a.seg_id, a.data FROM analysis a JOIN segs s ON s.id=a.seg_id WHERE s.chapter_id=?",
                new String[]{"" + id})) {
            boolean first = true;
            while (c.moveToNext()) {
                if (!first) s.append(',');
                first = false;
                s.append('"').append(c.getLong(0)).append("\":").append(c.getString(1));
            }
        }
        return s.append("}}").toString();
    }

    Map<Long, String> titles() {
        Map<Long, String> t = new HashMap<>();
        if (content == null) return t;
        try (Cursor c = content.rawQuery("SELECT id, title FROM books", null)) {
            while (c.moveToNext()) t.put(c.getLong(0), c.getString(1));
        }
        return t;
    }

    // ---------- saved words ----------

    JSONArray vocab() throws JSONException {
        JSONArray a = rows(user, "SELECT * FROM vocab WHERE NOT deleted ORDER BY added DESC, id DESC");
        Map<Long, String> t = titles();
        for (int i = 0; i < a.length(); i++) {
            JSONObject v = a.getJSONObject(i);
            v.put("info", parse(v.optString("info", "{}")));
            v.put("book", t.getOrDefault(v.optLong("book_id"), ""));
        }
        return a;
    }

    JSONObject addWord(JSONObject w) throws JSONException {
        String lemma = w.optString("lemma");
        if (lemma.isEmpty()) lemma = w.optString("word");
        JSONObject old = one(user, "SELECT id, deleted FROM vocab WHERE lemma=? AND lang=? AND book_id=?",
                lemma, w.optString("lang"), w.optLong("book_id"));
        String info = w.has("info") ? w.get("info").toString() : "{}";
        dirty = true;
        if (old != null && old.optLong("deleted") == 0) return new JSONObject().put("id", old.getLong("id")).put("existing", true);
        ContentValues v = new ContentValues();
        v.put("word", w.optString("word"));
        v.put("info", info);
        v.put("context", w.optString("context"));
        v.put("updated", now());
        v.put("deleted", 0);
        if (old != null) {
            user.update("vocab", v, "id=?", new String[]{"" + old.getLong("id")});
            return new JSONObject().put("id", old.getLong("id"));
        }
        v.put("uid", uid());
        v.put("book_id", w.optLong("book_id"));
        v.put("lang", w.optString("lang"));
        v.put("lemma", lemma);
        v.put("added", stamp());
        return new JSONObject().put("id", user.insert("vocab", null, v));
    }

    static String uid() { return UUID.randomUUID().toString().replace("-", "").substring(0, 16); }

    JSONObject softDelete(String table, int id) {
        user.execSQL("UPDATE " + table + " SET deleted=1, updated=? WHERE id=?", new Object[]{now(), id});
        dirty = true;
        return ok();
    }

    // ---------- marks ----------

    JSONArray marks(int bookId) throws JSONException {
        JSONArray a = rows(user, "SELECT * FROM marks WHERE book_id=? AND NOT deleted ORDER BY sp, si", bookId);
        Map<Long, JSONObject> chs = new HashMap<>();
        JSONArray cs = rows(content, "SELECT id, idx, title FROM chapters WHERE book_id=?", bookId);
        for (int i = 0; i < cs.length(); i++) chs.put(cs.getJSONObject(i).getLong("id"), cs.getJSONObject(i));
        java.util.List<JSONObject> list = new java.util.ArrayList<>();
        for (int i = 0; i < a.length(); i++) {
            JSONObject mk = a.getJSONObject(i);
            JSONObject ch = chs.get(mk.optLong("chapter_id"));
            if (ch == null) continue;
            mk.put("ch_idx", ch.getLong("idx")).put("ch_title", ch.optString("title"));
            list.add(mk);
        }
        list.sort((x, y) -> {
            int c = Long.compare(x.optLong("ch_idx"), y.optLong("ch_idx"));
            if (c == 0) c = Long.compare(x.optLong("sp"), y.optLong("sp"));
            return c != 0 ? c : Long.compare(x.optLong("si"), y.optLong("si"));
        });
        return new JSONArray(list);
    }

    JSONObject addMark(JSONObject b) throws Exception {
        String kind = b.optString("kind", "highlight");
        if (!kind.equals("highlight") && !kind.equals("bookmark")) throw new Fail(400, "Unknown kind of mark");
        if (kind.equals("bookmark")) {
            JSONObject old = one(user, "SELECT * FROM marks WHERE kind='bookmark' AND chapter_id=? AND sp=? AND NOT deleted",
                    b.optLong("chapter_id"), b.optLong("sp"));
            if (old != null) return old;
        }
        ContentValues v = new ContentValues();
        v.put("uid", uid());
        v.put("book_id", b.optLong("book_id"));
        v.put("chapter_id", b.optLong("chapter_id"));
        v.put("kind", kind);
        v.put("sp", b.optLong("sp"));
        v.put("si", b.optLong("si", -1));
        v.put("ep", b.isNull("ep") ? b.optLong("sp") : b.optLong("ep"));
        v.put("ei", b.optLong("ei", -1));
        if (!b.isNull("color")) v.put("color", b.optString("color"));
        v.put("note", b.optString("note").trim());
        String q = b.optString("quote").trim();
        v.put("quote", q.length() > 600 ? q.substring(0, 600) : q);
        v.put("created", stamp());
        v.put("updated", now());
        long id = user.insert("marks", null, v);
        dirty = true;
        return one(user, "SELECT * FROM marks WHERE id=?", id);
    }

    JSONObject editMark(int id, JSONObject b) throws JSONException {
        ContentValues v = new ContentValues();
        if (b.has("color") && !b.isNull("color")) v.put("color", b.getString("color"));
        if (b.has("note") && !b.isNull("note")) v.put("note", b.getString("note").trim());
        v.put("updated", now());
        user.update("marks", v, "id=?", new String[]{"" + id});
        dirty = true;
        return one(user, "SELECT * FROM marks WHERE id=?", id);
    }

    // ---------- sync with the PC ----------

    JSONObject phoneStatus() throws JSONException {
        File f = newest("content", ".db");
        File pc = newest("pc", ".json");
        return new JSONObject().put("files", Environment.isExternalStorageManager())
                .put("library_at", f != null ? f.lastModified() : 0)
                .put("pc_at", pc != null ? pc.lastModified() : 0)
                .put("synced_at", Long.parseLong(meta("pushed", "0")));
    }

    String meta(String k, String def) {
        try (Cursor c = user.rawQuery("SELECT value FROM meta WHERE key=?", new String[]{k})) {
            return c.moveToFirst() ? c.getString(0) : def;
        }
    }

    void setMeta(String k, String v) {
        user.execSQL("INSERT OR REPLACE INTO meta VALUES(?,?)", new Object[]{k, v});
    }

    /** Take the PC's newer edits (pc.json). Returns how many rows changed. */
    int mergePc() throws Exception {
        File f = newest("pc", ".json");
        if (f == null || !Environment.isExternalStorageManager()) return 0;
        String seen = f.lastModified() + ":" + f.length();
        if (seen.equals(meta("pc_seen", ""))) return 0;
        JSONObject d = new JSONObject(new String(Files.readAllBytes(f.toPath()), StandardCharsets.UTF_8));
        int n = mergeTable("vocab", VOCAB_COLS, d.optJSONArray("vocab")) + mergeTable("marks", MARK_COLS, d.optJSONArray("marks"));
        JSONArray ps = d.optJSONArray("positions");
        for (int i = 0; ps != null && i < ps.length(); i++) {
            JSONObject p = ps.getJSONObject(i);
            JSONObject mine = one(user, "SELECT at FROM pos WHERE book_id=?", p.getLong("book_id"));
            if (mine != null && mine.optLong("at") >= p.optLong("at")) continue;
            user.execSQL("INSERT INTO pos(book_id, chapter, seg, at, opened) VALUES(?,?,?,?,?) ON CONFLICT(book_id) DO UPDATE SET " +
                            "chapter=excluded.chapter, seg=excluded.seg, at=excluded.at",
                    new Object[]{p.getLong("book_id"), p.optLong("chapter"), p.optLong("seg"), p.optLong("at"), 0});
            n++;
        }
        setMeta("pc_seen", seen);
        tidy("pc", ".json", f);
        return n;
    }

    int mergeTable(String table, String[] cols, JSONArray rows) throws JSONException {
        int n = 0;
        for (int i = 0; rows != null && i < rows.length(); i++) {
            JSONObject r = rows.getJSONObject(i);
            String uid = r.optString("uid");
            if (uid.isEmpty()) continue;
            JSONObject mine = one(user, "SELECT id, updated FROM " + table + " WHERE uid=?", uid);
            if (mine != null && mine.optLong("updated") >= r.optLong("updated")) continue;
            ContentValues v = new ContentValues();
            for (String c : cols) {
                Object x = r.opt(c);
                if (x == null || x == JSONObject.NULL) v.putNull(c);
                else if (x instanceof Number) v.put(c, ((Number) x).longValue());
                else v.put(c, x.toString());
            }
            if (mine != null) user.update(table, v, "id=?", new String[]{"" + mine.getLong("id")});
            else user.insert(table, null, v);
            n++;
        }
        return n;
    }

    /** Publish everything done on the phone (phone.json), for the PC to merge. */
    synchronized void writePhoneJson() {
        File dir = folder();
        if (!Environment.isExternalStorageManager()) return;
        try {
            JSONObject d = new JSONObject().put("app", "lector").put("schema", 1).put("from", "phone").put("at", now());
            d.put("vocab", rows(user, "SELECT " + String.join(", ", VOCAB_COLS) + " FROM vocab"));
            d.put("marks", rows(user, "SELECT " + String.join(", ", MARK_COLS) + " FROM marks"));
            d.put("positions", rows(user, "SELECT book_id, chapter, seg, at FROM pos WHERE at > 0"));
            dir.mkdirs();
            File part = new File(dir, "phone.json.part");
            try (FileOutputStream o = new FileOutputStream(part)) {
                o.write(d.toString().getBytes(StandardCharsets.UTF_8));
            }
            File dest = new File(dir, "phone.json");
            if (!part.renameTo(dest)) {
                dest.delete();
                part.renameTo(dest);
            }
            // Cross Device only shows the PC files Android has indexed: register the new phone.json
            android.media.MediaScannerConnection.scanFile(ctx, new String[]{dest.getPath()}, new String[]{"application/json"}, null);
            dirty = false;
            setMeta("pushed", "" + now());
        } catch (Exception ignored) {
        }
    }
}
