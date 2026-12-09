// The code editor in the canvas side panel: CodeMirror 6 with Python and SQL.
//
// `npm run build` in this folder bundles it into src/analysis_graph/static/codemirror.js, a
// plain script that sets globalThis.__agCM. widget.py puts that script in front of widget.js
// for notebooks, and tab.js loads it before widget.js in the canvas tab, so the editor works
// offline with no CDN. widget.js falls back to its simple textarea editor if it is missing.
//
// Colours come from CSS: tokens get tok-* classes (classHighlighter) and the editor reads the
// --ag-* variables, so widget.css styles it for light and dark like the rest of the canvas.

import { EditorState, Compartment, Prec } from "@codemirror/state";
import {
  EditorView, keymap, lineNumbers, highlightActiveLineGutter, highlightSpecialChars, drawSelection,
  dropCursor, rectangularSelection, crosshairCursor, highlightActiveLine, placeholder,
} from "@codemirror/view";
import { defaultKeymap, history, historyKeymap, indentWithTab, toggleComment } from "@codemirror/commands";
import {
  foldGutter, indentOnInput, syntaxHighlighting, bracketMatching, foldKeymap, indentUnit,
} from "@codemirror/language";
import { classHighlighter } from "@lezer/highlight";
import { highlightSelectionMatches, searchKeymap, search } from "@codemirror/search";
import {
  autocompletion, completionKeymap, closeBrackets, closeBracketsKeymap, completeAnyWord,
} from "@codemirror/autocomplete";
import { python } from "@codemirror/lang-python";
import { sql, StandardSQL } from "@codemirror/lang-sql";

export function languageFor(file) {
  if (!file || /\.pyw?$/i.test(file)) return "python";
  if (/\.(sql|hql|prql)$/i.test(file)) return "sql";
  return "text";
}

function languageExtension(lang) {
  if (lang === "python") return [python()];
  if (lang === "sql") {
    const s = sql({ dialect: StandardSQL, upperCaseKeywords: true });
    // SQL keywords, plus table and column names already written in the file
    return [s, s.language.data.of({ autocomplete: completeAnyWord })];
  }
  return [EditorState.languageData.of(() => [{ autocomplete: completeAnyWord }])];
}

const theme = EditorView.theme({
  "&": { height: "100%", color: "var(--ag-ink)", backgroundColor: "transparent", fontSize: "13.5px" },
  "&.cm-focused": { outline: "none" },
  ".cm-scroller": { fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace", lineHeight: "1.55" },
  ".cm-content": { caretColor: "var(--ag-ink)", padding: "8px 0 40px" },
  ".cm-cursor, .cm-dropCursor": { borderLeftColor: "var(--ag-ink)", borderLeftWidth: "2px" },
  ".cm-gutters": { backgroundColor: "transparent", color: "var(--ag-stale)", borderRight: "1px solid var(--ag-border)" },
  ".cm-lineNumbers .cm-gutterElement": { padding: "0 8px 0 12px" },
  ".cm-activeLine": { backgroundColor: "var(--ag-accent-soft)" },
  ".cm-activeLineGutter": { backgroundColor: "transparent", color: "var(--ag-ink)" },
  "&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground, ::selection":
    { backgroundColor: "var(--ag-cm-selection) !important" },
  ".cm-selectionMatch": { backgroundColor: "var(--ag-cm-match)" },
  "&.cm-focused .cm-matchingBracket": { backgroundColor: "var(--ag-cm-match)", outline: "1px solid var(--ag-accent)" },
  "&.cm-focused .cm-nonmatchingBracket": { color: "var(--ag-err)" },
  ".cm-foldPlaceholder": { backgroundColor: "var(--ag-accent-soft)", border: "none", color: "var(--ag-muted)" },
  ".cm-tooltip": { backgroundColor: "var(--ag-panel)", color: "var(--ag-ink)", border: "1px solid var(--ag-border)", borderRadius: "6px", boxShadow: "var(--ag-shadow)" },
  ".cm-tooltip-autocomplete > ul > li": { padding: "2px 8px !important" },
  ".cm-tooltip-autocomplete > ul > li[aria-selected]": { backgroundColor: "var(--ag-accent)", color: "#fff" },
  ".cm-completionDetail": { color: "var(--ag-muted)", fontStyle: "normal", marginLeft: "1em" },
  ".cm-panels": { backgroundColor: "var(--ag-panel)", color: "var(--ag-ink)" },
  ".cm-panels-top": { borderBottom: "1px solid var(--ag-border)" },
  ".cm-panels-bottom": { borderTop: "1px solid var(--ag-border)" },
  ".cm-panel.cm-search": { padding: "6px 28px 6px 8px", fontSize: "13px" },
  ".cm-panel.cm-search input, .cm-panel.cm-search button, .cm-panel.cm-search label": { fontSize: "13px" },
  ".cm-textfield": { border: "1px solid var(--ag-border)", borderRadius: "4px", backgroundColor: "var(--ag-code-bg)", color: "var(--ag-ink)", padding: "2px 6px" },
  ".cm-button": { backgroundImage: "none", backgroundColor: "var(--ag-panel)", border: "1px solid var(--ag-border)", borderRadius: "4px", color: "var(--ag-ink)" },
  ".cm-searchMatch": { backgroundColor: "var(--ag-cm-match)", outline: "1px solid var(--ag-run)" },
  ".cm-searchMatch.cm-searchMatch-selected": { backgroundColor: "var(--ag-cm-selection)" },
});

/**
 * Make an editor inside `parent`.
 *   language: "python" | "sql" | "text" (see languageFor)
 *   onChange(text), onSave(), onEscape() -> true if handled
 * Returns { view, getText(), setText(text), focus(), destroy() }.
 */
export function createEditor({ parent, doc = "", language = "python", onChange, onSave, onEscape }) {
  const lang = new Compartment();
  let quiet = false; // setText from the file on disk is not a user edit
  const state = EditorState.create({
    doc,
    extensions: [
      lineNumbers(), highlightActiveLineGutter(), highlightSpecialChars(), history(), foldGutter(),
      drawSelection(), dropCursor(), EditorState.allowMultipleSelections.of(true), indentOnInput(),
      syntaxHighlighting(classHighlighter), bracketMatching(), closeBrackets(),
      autocompletion({ activateOnTyping: true }), rectangularSelection(), crosshairCursor(),
      highlightActiveLine(), highlightSelectionMatches(), search({ top: true }),
      indentUnit.of("    "), EditorState.tabSize.of(4),
      placeholder("Empty file"),
      lang.of(languageExtension(language)),
      Prec.highest(keymap.of([
        { key: "Mod-s", preventDefault: true, run: () => { onSave?.(); return true; } },
      ])),
      keymap.of([
        ...closeBracketsKeymap, ...defaultKeymap, ...searchKeymap, ...historyKeymap, ...foldKeymap,
        ...completionKeymap, indentWithTab,
        { key: "Mod-/", run: toggleComment },
      ]),
      // Esc reaches the canvas only when the editor had no use for it (search, completion…)
      Prec.lowest(keymap.of([{ key: "Escape", run: () => !!onEscape?.() }])),
      EditorView.updateListener.of((u) => { if (u.docChanged && !quiet) onChange?.(u.state.doc.toString()); }),
      theme,
    ],
  });
  const view = new EditorView({ state, parent });
  return {
    view,
    getText: () => view.state.doc.toString(),
    // Replace the text (a newer copy from disk), keeping the cursor where it was.
    setText(text) {
      const cur = view.state.doc.toString();
      if (cur === text) return;
      let from = 0;
      while (from < cur.length && from < text.length && cur[from] === text[from]) from++;
      let a = cur.length, b = text.length;
      while (a > from && b > from && cur[a - 1] === text[b - 1]) { a--; b--; }
      quiet = true;
      try { // the selection maps through the change, so the cursor stays put
        view.dispatch({ changes: { from, to: a, insert: text.slice(from, b) } });
      } finally { quiet = false; }
    },
    setLanguage(l) { view.dispatch({ effects: lang.reconfigure(languageExtension(l)) }); },
    focus() { view.focus(); },
    destroy() { view.destroy(); },
  };
}

globalThis.__agCM = { createEditor, languageFor };
