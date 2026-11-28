/** Unified-diff parser: files, hunks, added/removed lines with NEW-file line numbers. */
export interface DiffLine { type: "add" | "del" | "ctx"; newLineNo: number | null; text: string; }
export interface DiffFile {
  oldPath: string; newPath: string;
  isNew: boolean; isDeleted: boolean; isRename: boolean;
  lines: DiffLine[];
  added: number; removed: number;
}
export interface ParsedDiff { files: DiffFile[]; totalAdded: number; totalRemoved: number; totalLines: number; }

export function parseDiff(diff: string): ParsedDiff {
  const files: DiffFile[] = [];
  let cur: DiffFile | null = null;
  let newLineNo = 0;
  for (const raw of diff.split(/\r?\n/)) {
    if (raw.startsWith("diff --git ")) {
      if (cur) files.push(cur);
      const m = raw.match(/^diff --git a\/(.+?) b\/(.+)$/);
      cur = { oldPath: m ? m[1] : "?", newPath: m ? m[2] : "?", isNew: false, isDeleted: false, isRename: false, lines: [], added: 0, removed: 0 };
      continue;
    }
    if (!cur) continue;
    if (raw.startsWith("new file mode")) cur.isNew = true;
    else if (raw.startsWith("deleted file mode")) cur.isDeleted = true;
    else if (raw.startsWith("rename from")) cur.isRename = true;
    else if (raw.startsWith("--- ")) { /* old path header */ }
    else if (raw.startsWith("+++ ")) { /* new path header */ }
    else if (raw.startsWith("@@")) {
      const m = raw.match(/\+(\d+)/);
      newLineNo = m ? parseInt(m[1], 10) : 1;
    } else if (raw.startsWith("+") && !raw.startsWith("+++")) {
      cur.lines.push({ type: "add", newLineNo, text: raw.slice(1) });
      cur.added++; newLineNo++;
    } else if (raw.startsWith("-") && !raw.startsWith("---")) {
      cur.lines.push({ type: "del", newLineNo: null, text: raw.slice(1) });
      cur.removed++;
    } else if (raw.startsWith(" ")) {
      cur.lines.push({ type: "ctx", newLineNo, text: raw.slice(1) });
      newLineNo++;
    }
  }
  if (cur) files.push(cur);
  const totalAdded = files.reduce((a, f) => a + f.added, 0);
  const totalRemoved = files.reduce((a, f) => a + f.removed, 0);
  return { files, totalAdded, totalRemoved, totalLines: totalAdded + totalRemoved };
}
