// Glyphs a paper's math font maps to control, private-use or replacement code points: no font draws them.
const GLYPH = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f-�\u{f0000}-\u{10ffff}]/u
const GLYPHS = new RegExp(GLYPH.source, 'gu')
// a word, or any letter of a script other than Latin and Greek: text to read, not symbols
const READABLE = /\p{L}{4,}|(?![\p{Script=Latin}\p{Script=Greek}])\p{L}/u

const symbols = (line: string) => !READABLE.test(line.replace(GLYPHS, ' '))
const broken = (line: string) => GLYPH.test(line) && symbols(line)

/** A section's extracted text for reading: missing glyphs dropped, and each formula the extraction split into
 * symbol lines as null. A formula runs from a line of symbols with missing glyphs to the last such line before
 * any readable one, and holds at least two lines. */
export function sectionParts(text: string): (string | null)[] {
  const lines = text.split('\n')
  const parts: (string | null)[] = []
  let prose: string[] = []
  for (let i = 0; i < lines.length; i++) {
    let end = i
    if (broken(lines[i]))
      for (let k = i + 1; k < lines.length && symbols(lines[k]); k++) if (broken(lines[k])) end = k
    if (lines.slice(i, end + 1).filter((line) => line.trim()).length > 1) {
      if (prose.length) parts.push(prose.join('\n'))
      parts.push(null)
      prose = []
      i = end
    } else prose.push(lines[i].replace(GLYPHS, ''))
  }
  if (prose.length) parts.push(prose.join('\n'))
  return parts
}
