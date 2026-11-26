const gradient = /(?:linear|radial|conic)-gradient\(/;
const backgroundProperties = [
  "background-image",
  "background-color",
  "background-size",
  "background-position",
  "background-repeat",
  "background-origin",
  "background-clip",
  "border-radius",
] as const;

export async function renderGradientBackground(
  slide: HTMLElement,
  win: Window,
) {
  const style = win.getComputedStyle(slide);
  const pseudos = ["::before", "::after"]
    .map((selector) => win.getComputedStyle(slide, selector))
    .filter(
      (layer) =>
        layer.content === '""' &&
        layer.position === "absolute" &&
        layer.display !== "none" &&
        layer.visibility === "visible" &&
        gradient.test(layer.backgroundImage),
    );
  if (!gradient.test(style.backgroundImage) && !pseudos.length) return;
  // Foreign objects can render self-contained CSS. Leave URL-backed backgrounds
  // to the main converter and avoid pulling network resources into the canvas.
  if (
    [style, ...pseudos].some((layer) => layer.backgroundImage.includes("url("))
  )
    return;

  const doc = slide.ownerDocument;
  const width = slide.clientWidth;
  const height = slide.clientHeight;
  if (!width || !height) return;
  const paint = doc.createElement("div");
  paint.style.cssText =
    "position:relative;width:100%;height:100%;overflow:hidden";
  for (const property of backgroundProperties)
    paint.style.setProperty(property, style.getPropertyValue(property));
  for (const pseudo of pseudos) {
    const layer = doc.createElement("div");
    layer.style.position = "absolute";
    for (const property of [
      ...backgroundProperties,
      "top",
      "right",
      "bottom",
      "left",
      "width",
      "height",
      "opacity",
      "transform",
    ])
      layer.style.setProperty(property, pseudo.getPropertyValue(property));
    paint.append(layer);
  }

  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}"><foreignObject width="100%" height="100%">${new XMLSerializer().serializeToString(paint)}</foreignObject></svg>`;
  const image = doc.createElement("img");
  image.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
  await image.decode();
  const canvas = doc.createElement("canvas");
  const scale = Math.min(1, 2000 / Math.max(width, height));
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("Could not render the slide gradient.");
  ctx.drawImage(image, 0, 0, canvas.width, canvas.height);

  canvas.style.cssText =
    "position:absolute;inset:0;width:100%;height:100%;pointer-events:none;z-index:-2147483648";
  if (style.position === "static") slide.style.position = "relative";
  slide.style.setProperty("background-image", "none", "important");
  slide.prepend(canvas);
  return canvas;
}
