/** matplotlib's viridis, the colour map the colourmap recipe paints with, as [place from 0 to 1, colour]. */
export const VIRIDIS: [number, string][] = [
  [0, '#440154'], [0.125, '#472d7b'], [0.25, '#3b528b'], [0.375, '#2c728e'], [0.5, '#21918c'],
  [0.625, '#28ae80'], [0.75, '#5ec962'], [0.875, '#addc30'], [1, '#fde725'],
]
// a double holds no more decimal digits than this for certain
const MOST_DIGITS = 15

/** The two ends of a field's range as the learner reads them, with the unit: very large and very small ones as a power of
 * ten, and with more than four digits only when it takes more to tell them apart. */
export function fieldRange(min: number, max: number, unit: string, language: string): [string, string] {
  const write = (n: number, digits: number) => {
    const long = Math.abs(n) >= 1e9 || (n !== 0 && Math.abs(n) < 1e-4)
    return [n.toLocaleString(language, { maximumSignificantDigits: digits, notation: long ? 'scientific' : 'standard' }), unit].filter(Boolean).join(' ')
  }
  let digits = 4
  while (digits < MOST_DIGITS && write(min, digits) === write(max, digits)) digits++
  return [write(min, digits), write(max, digits)]
}
