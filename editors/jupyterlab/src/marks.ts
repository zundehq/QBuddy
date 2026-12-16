// Where QBuddy's mark goes in a cell or a file, as CodeMirror offsets: the edit's old text if it is there, else the
// line QBuddy names, without its indentation. The same rule as VS Code's underline (editors/vscode/extension.js).

export interface Span {
  from: number;
  to: number;
}

export function spanIn(text: string, line: number, old: string | null): Span {
  if (old) {
    const trimmed = old.replace(/\s+$/, '');
    const at = trimmed ? text.indexOf(trimmed) : -1;
    if (at >= 0) return { from: at, to: at + trimmed.length };
  }
  const lines = text.split('\n');
  const index = Math.min(Math.max(line - 1, 0), Math.max(lines.length - 1, 0));
  let start = 0;
  for (let i = 0; i < index; i++) start += lines[i].length + 1;
  const content = lines[index] || '';
  const indent = content.length - content.trimStart().length;
  const end = Math.max(content.trimEnd().length, indent + 1);
  return { from: Math.min(start + indent, text.length), to: Math.min(start + end, text.length) };
}

// A place QBuddy names, as the server sees it: a path from the folder JupyterLab serves, and in a notebook the
// cell's index among all its cells, counting from 0, as the notebook is saved.
export interface Place {
  path: string;
  cell: number | null;
  line: number;
}

// The path of FILE, named from the project's folder, from the folder JupyterLab serves; null if it leaves the
// project.
export function served(projectPath: string, file: string): string | null {
  const parts: string[] = projectPath ? projectPath.split('/').filter(Boolean) : [];
  const depth = parts.length;
  for (const part of file.replace(/\\/g, '/').split('/')) {
    if (part === '' || part === '.') continue;
    if (part === '..') {
      if (parts.length <= depth) return null;
      parts.pop();
    } else {
      parts.push(part);
    }
  }
  return parts.join('/');
}
