package app.lector;

import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** The offline German dictionary (vendor/dict/de.sqlite), a straight port of app/dictionary.py. */
public class Dict {
    static final Map<String, String> ARTICLE = Map.of("m", "der", "f", "die", "n", "das", "pl", "die");
    static final Map<String, String> POS_NAME = Map.ofEntries(Map.entry("noun", "noun"), Map.entry("verb", "verb"),
            Map.entry("adj", "adjective"), Map.entry("adv", "adverb"), Map.entry("prep", "preposition"),
            Map.entry("conj", "conjunction"), Map.entry("pron", "pronoun"), Map.entry("det", "determiner"),
            Map.entry("article", "article"), Map.entry("num", "number"), Map.entry("particle", "particle"),
            Map.entry("intj", "interjection"), Map.entry("postp", "postposition"), Map.entry("contraction", "contraction"));

    final Context ctx;
    SQLiteDatabase db;

    Dict(Context ctx) { this.ctx = ctx; }

    /** The dictionary ships inside the app; SQLite needs it as a real file, so it's copied out once per version. */
    SQLiteDatabase db() {
        if (db != null) return db;
        File f = new File(ctx.getFilesDir(), "de.sqlite");
        try {
            long version = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0).lastUpdateTime;
            File mark = new File(ctx.getFilesDir(), "de.version");
            String have = mark.exists() ? new String(java.nio.file.Files.readAllBytes(mark.toPath())) : "";
            if (!f.exists() || !have.equals("" + version)) {
                try (InputStream in = ctx.getAssets().open("vendor/dict/de.sqlite");
                     FileOutputStream out = new FileOutputStream(f)) {
                    byte[] buf = new byte[1 << 16];
                    int n;
                    while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
                }
                java.nio.file.Files.write(mark.toPath(), ("" + version).getBytes());
            }
            db = SQLiteDatabase.openDatabase(f.getPath(), null, SQLiteDatabase.OPEN_READONLY);
        } catch (Exception e) {
            db = null;
        }
        return db;
    }

    static class Row {
        long id, rank;
        boolean hasRank;
        String word, pos, gender, plural, gen, info, glosses, via;
    }

    static String str(Cursor c, String col) {
        int i = c.getColumnIndex(col);
        return i < 0 || c.isNull(i) ? "" : c.getString(i);
    }

    static Row read(Cursor c) {
        Row r = new Row();
        r.id = c.getLong(c.getColumnIndex("id"));
        int ri = c.getColumnIndex("rank");
        r.hasRank = !c.isNull(ri);
        r.rank = r.hasRank ? c.getLong(ri) : 0;
        r.word = str(c, "word"); r.pos = str(c, "pos"); r.gender = str(c, "gender");
        r.plural = str(c, "plural"); r.gen = str(c, "gen"); r.info = str(c, "info");
        r.glosses = str(c, "glosses"); r.via = str(c, "via");
        return r;
    }

    JSONObject entry(Row r, String via) throws JSONException {
        String g = r.gender.split(",", -1)[0];
        JSONArray genders = new JSONArray();
        for (String x : r.gender.split(",")) if (!x.isEmpty()) genders.put(x);
        JSONObject e = new JSONObject().put("word", r.word).put("pos", r.pos)
                .put("pos_name", POS_NAME.getOrDefault(r.pos, r.pos)).put("gender", g).put("genders", genders)
                .put("article", r.pos.equals("noun") ? ARTICLE.getOrDefault(g, "") : "")
                .put("plural", r.plural).put("genitive", r.gen)
                .put("info", r.info.isEmpty() ? new JSONObject() : new JSONObject(r.info))
                .put("meanings", new JSONArray(r.glosses.isEmpty() ? "[]" : r.glosses))
                .put("rank", r.hasRank ? (Object) r.rank : JSONObject.NULL);
        e.put("short", shortOf(e.getJSONArray("meanings"), 2));
        if (via != null && !via.equals(r.word)) e.put("form", via);
        e.put("forms_text", formsText(e));
        return e;
    }

    static String shortOf(JSONArray meanings, int n) throws JSONException {
        List<String> out = new ArrayList<>();
        for (int i = 0; i < Math.min(n, meanings.length()); i++) {
            String m = meanings.getString(i).replaceAll("\\s*\\([^()]{18,}\\)", "");
            m = m.replaceAll("^[ ;,]+|[ ;,]+$", "");
            if (!m.isEmpty() && !out.contains(m)) out.add(m);
        }
        return String.join("; ", out);
    }

    static String formsText(JSONObject e) throws JSONException {
        JSONObject i = e.getJSONObject("info");
        String pos = e.optString("pos");
        if (pos.equals("verb") && (!i.optString("praet").isEmpty() || !i.optString("pp").isEmpty())) {
            List<String> aux = new ArrayList<>();
            String a = i.optString("aux");
            for (String x : (a.isEmpty() ? "haben" : a).split(" / ")) {
                if (x.equals("haben") && !aux.contains("hat")) aux.add("hat");
                if (x.equals("sein") && !aux.contains("ist")) aux.add("ist");
            }
            String au = aux.isEmpty() ? "hat" : String.join("/", aux);
            List<String> parts = new ArrayList<>();
            if (!i.optString("pres3").isEmpty()) parts.add("er " + i.optString("pres3"));
            if (!i.optString("praet").isEmpty()) parts.add(i.optString("praet"));
            if (!i.optString("pp").isEmpty()) parts.add(au + " " + i.optString("pp"));
            return String.join(", ", parts);
        }
        if (pos.equals("adj") && !i.optString("comp").isEmpty()) {
            return i.optString("sup").isEmpty() ? i.optString("comp") : i.optString("comp") + ", " + i.optString("sup");
        }
        String pl = e.optString("plural"), gen = e.optString("genitive"), g = e.optString("gender");
        if (pos.equals("noun") && (!pl.isEmpty() || !gen.isEmpty())) {
            List<String> parts = new ArrayList<>();
            if (!gen.isEmpty() && (g.equals("m") || g.equals("n"))) parts.add("des " + gen);
            if (!pl.isEmpty()) parts.add("die " + pl);
            return String.join(", ", parts);
        }
        return "";
    }

    static String clean(String w) {
        return w == null ? "" : w.replaceAll("^[^\\p{L}\\p{N}_]+|[^\\p{L}\\p{N}_]+$", "").trim();
    }

    List<Row> ranked(String w) {
        List<Row> rows = new ArrayList<>();
        try (Cursor c = db().rawQuery("SELECT w.*, f.form AS via FROM form f JOIN word w ON w.id = f.word_id WHERE f.form = ? " +
                "UNION SELECT w.*, w.word AS via FROM word w WHERE w.word = ? COLLATE NOCASE", new String[]{w, w})) {
            while (c.moveToNext()) rows.add(read(c));
        }
        boolean upper = !w.isEmpty() && Character.isUpperCase(w.charAt(0));
        rows.sort((a, b) -> {
            // same capitalization first, then a capitalized word that is itself the entry, then the commoner word
            int c = Boolean.compare(b.via.equals(w), a.via.equals(w));
            if (c != 0) return c;
            c = Boolean.compare(upper && b.word.equals(w), upper && a.word.equals(w));
            if (c != 0) return c;
            long ra = a.hasRank ? a.rank : 1_000_000, rb = b.hasRank ? b.rank : 1_000_000;
            return Long.compare(ra, rb);
        });
        return rows;
    }

    JSONArray lookup(String word, int limit) throws JSONException {
        JSONArray out = new JSONArray();
        if (db() == null) return out;
        String w = clean(word);
        if (w.isEmpty()) return out;
        Set<Long> seen = new HashSet<>();
        for (Row r : ranked(w)) {
            if (seen.add(r.id)) out.put(entry(r, r.via));
            if (out.length() >= limit) return out;
        }
        if (out.length() == 0 && Character.isUpperCase(w.charAt(0))) {
            JSONObject c = compound(w);
            if (c != null) out.put(c);
        }
        return out;
    }

    /** An unknown capitalized word read as a compound noun: its last part decides gender and plural. */
    JSONObject compound(String w) throws JSONException {
        for (int i = 1; i < w.length() - 3; i++) {
            String rest = w.substring(i);
            String head = rest.substring(0, 1).toUpperCase() + rest.substring(1).toLowerCase();
            Row r = null;
            try (Cursor c = db().rawQuery("SELECT * FROM word WHERE word = ? COLLATE NOCASE AND word = ? AND pos = 'noun' " +
                    "AND gender != '' ORDER BY rank LIMIT 1", new String[]{head, head})) {
                if (c.moveToFirst()) r = read(c);
            }
            if (r == null) continue;
            JSONObject e = entry(r, null);
            String first = w.substring(0, i);
            String joint = first.endsWith("s") && first.length() > 3 ? first.replaceAll("s+$", "") : first;
            String pl = e.optString("plural"), gen = e.optString("genitive");
            JSONArray meanings = new JSONArray().put("compound: " + first + " + " + e.optString("article") + " " + head
                    + " (" + e.getJSONArray("meanings").optString(0) + ")");
            e.put("word", w).remove("form");
            e.put("compound", new JSONArray().put(first).put(head))
                    .put("plural", pl.isEmpty() ? "" : first + pl.toLowerCase())
                    .put("genitive", gen.isEmpty() ? "" : first + gen.toLowerCase())
                    .put("meanings", meanings);
            JSONArray fe = lookup(joint, 1);
            if (fe.length() == 0) fe = lookup(first, 1);
            if (fe.length() > 0) meanings.put(first + ": " + fe.getJSONObject(0).getJSONArray("meanings").optString(0));
            e.put("forms_text", formsText(e));
            return e;
        }
        return null;
    }
}
