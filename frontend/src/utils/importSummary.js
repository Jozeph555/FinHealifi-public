// Рядки підсумку імпорту виписки за відповіддю POST /import/statement/confirm.

// Якщо після імпорту видалено щонайменше стільки дублікатів, скільки створено транзакцій,
// нових транзакцій не додалося: «Нових транзакцій немає: усі N уже були додані раніше.»
// (і окремо кількість пропущених рядків). Інакше — кількість імпортованих (і пропущених)
// та, якщо були, кількість видалених дублікатів.
export function importSummaryLines(result) {
  const created = result?.created ?? 0;
  const skipped = result?.skipped ?? 0;
  const duplicates = result?.duplicates_removed ?? 0;
  if (created > 0 && duplicates >= created) {
    const lines = [`Нових транзакцій немає: усі ${created} уже були додані раніше.`];
    if (skipped > 0) lines.push(`Пропущено рядків: ${skipped}.`);
    return lines;
  }
  const lines = [`Імпортовано ${created} транзакцій${skipped > 0 ? `, пропущено ${skipped}` : ""}.`];
  if (duplicates > 0) {
    lines.push(`З них ${duplicates} виявилися дублікатами вже наявних транзакцій — видалено автоматично.`);
  }
  return lines;
}
