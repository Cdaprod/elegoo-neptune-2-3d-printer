// Shared immutable plate identity; navigation never grants print authority.
export function plateSelection(packageSha, plateId = '') {
  if (!/^[0-9a-f]{64}$/.test(String(packageSha || ''))) return null;
  const plate = String(plateId ?? '');
  if (plate && (!/^[1-9][0-9]*$/.test(plate) || Number(plate) > 100)) return null;
  return Object.freeze({ packageSha: String(packageSha), plateId: plate });
}

export function matchingSources(item, selection) {
  return (item.source_packages || []).filter(source => !selection ||
    (source.source_sha256 === selection.packageSha &&
      (!selection.plateId || String(source.plate) === selection.plateId)));
}

export function focusMessage(selection) {
  return { type: 'neptune:focus-package', sha256: selection.packageSha, plate: selection.plateId };
}

export async function fetchPlateInventory(selection, signal) {
  const response = await fetch('/api/fabrication/slicer-projects/' + selection.packageSha + '/plates', {
    credentials: 'same-origin',
    signal,
  });
  if (!response.ok) throw new Error('Plate inventory unavailable (' + response.status + ')');
  const data = await response.json();
  if (data.package_sha !== selection.packageSha || !Array.isArray(data.plates)) {
    throw new Error('Plate inventory identity mismatch');
  }
  return data;
}
