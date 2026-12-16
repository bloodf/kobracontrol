// OrcaSlicer puts its own element styles (button, input, th, a, body…) into every plugin page, unlayered, in
// <style id="orca-plugin-defaults">. 5.x's PrimeVue class rules beat them. Foundation 6 sits in cascade layers, which any
// unlayered rule beats: buttons turned host-teal with white text and a border. Moved into a layer under all the others,
// the host's rules style only what nothing else styles, as before.
export function layerHostStyles(doc: Document = document): void {
  const host = doc.getElementById('orca-plugin-defaults');
  if (!host) return;
  const order = doc.createElement('style');
  order.textContent = '@layer orca-host;';   // declared before every other layer: the lowest
  doc.head.prepend(order);
  host.textContent = `@layer orca-host { ${host.textContent} }`;
}
