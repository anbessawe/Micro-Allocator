import { screen, within } from "@testing-library/react";

/**
 * The DataTable grids' data-row lookup shared by the test suites.
 *
 * A `<DataTable>` row carries the selection checkbox (aria-label
 * "Select row N"); the header row and any nested rows do not, so the
 * checkbox is the reliable discriminator between a DATA row and the rest.
 * The cleanup slice (2026-12-25) extracted this from the ten copy-pasted
 * inline lookups (`.getAllByRole("row").find(row => within(row)
 * .queryAllByLabelText(/Select row/).length === 1)`) across the four
 * import/report test files.
 */

/** The first data row (the one carrying the selection checkbox). */
export function firstDataRow(): HTMLElement {
  const row = screen
    .getAllByRole("row")
    .find(
      (candidate) =>
        within(candidate).queryAllByLabelText(/Select row/).length === 1,
    );
  if (row === undefined) {
    throw new Error("no data row (a row carrying a 'Select row' checkbox) found");
  }
  return row as HTMLElement;
}

/** Every data row (the rows carrying the selection checkbox). */
export function dataRows(): HTMLElement[] {
  return screen
    .getAllByRole("row")
    .filter(
      (candidate) =>
        within(candidate).queryAllByLabelText(/Select row/).length === 1,
    ) as HTMLElement[];
}

/** The data row whose cells contain ``text`` (the substring match). */
export function dataRowContaining(text: string): HTMLElement {
  const row = dataRows().find((candidate) =>
    within(candidate)
      .queryAllByRole("cell")
      .some((cell) => cell.textContent?.includes(text)),
  );
  if (row === undefined) {
    throw new Error(`no data row containing "${text}" found`);
  }
  return row;
}