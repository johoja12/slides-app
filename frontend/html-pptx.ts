import converterURL from "../node_modules/dom-to-pptx/dist/dom-to-pptx.bundle.js?url";

import { renderGradientBackground } from "./pptx-background";

type Converter = {
  exportToPptx(
    slides: Element[],
    options: { skipDownload: boolean },
  ): Promise<Blob>;
};

export async function convertHtmlDeck(
  frame: HTMLIFrameElement,
  source: string,
  count: number,
) {
  const win = frame.contentWindow as
    (Window & { domToPptx?: Converter }) | null;
  const doc = frame.contentDocument;
  const expected = new URL(source, location.href);
  if (
    !win ||
    !doc?.body ||
    win.location.href.split("#")[0] !== expected.href.split("#")[0]
  ) {
    throw new Error(
      "The presentation is unavailable for export. Reload and try again.",
    );
  }

  let slides = Array.from(doc.querySelectorAll<HTMLElement>("[data-slide]"));
  if (!slides.length) {
    slides = Array.from(
      doc.querySelectorAll<HTMLElement>(".reveal .slides section, .slide"),
    ).filter((slide) => !slide.querySelector("section, .slide"));
  }
  if (!slides.length && count === 1) slides = [doc.body];
  if (
    !slides.length ||
    slides.length > 500 ||
    (count > 1 && count !== slides.length)
  ) {
    throw new Error(
      "This deck does not expose its slides for PowerPoint export.",
    );
  }

  // Run the converter with the deck's own DOM and canvas constructors.
  const script = doc.createElement("script");
  script.src = converterURL;
  await new Promise<void>((resolve, reject) => {
    script.onload = () => resolve();
    script.onerror = () =>
      reject(new Error("Could not load the PowerPoint converter."));
    doc.head.append(script);
  }).finally(() => script.remove());
  if (frame.contentDocument !== doc || !win.domToPptx) {
    throw new Error("The presentation changed. Reload and try again.");
  }

  const previous = slides.map((slide) => ({
    style: slide.getAttribute("style"),
    hidden: slide.getAttribute("hidden"),
  }));
  const style = doc.createElement("style");
  style.textContent =
    "slides-player { display: none !important } [data-player-fit] { zoom: 1 !important }";
  doc.head.append(style);
  const backgrounds: HTMLCanvasElement[] = [];
  try {
    for (const slide of slides) {
      slide.removeAttribute("hidden");
      const computed = win.getComputedStyle(slide);
      if (computed.display === "none")
        slide.style.setProperty("display", "block", "important");
      if (computed.visibility === "hidden")
        slide.style.setProperty("visibility", "visible", "important");
      if (computed.opacity === "0")
        slide.style.setProperty("opacity", "1", "important");
      const { width, height } = slide.getBoundingClientRect();
      if (!width || !height)
        throw new Error("A slide could not be laid out for PowerPoint export.");
      const background = await renderGradientBackground(slide, win);
      if (background) backgrounds.push(background);
    }
    const blob = await win.domToPptx.exportToPptx(slides, {
      skipDownload: true,
    });
    if (frame.contentDocument !== doc || !blob.size) {
      throw new Error("Could not generate PowerPoint. Reload and try again.");
    }
    const hasMotion = doc.querySelector(
      "#pptx-animations, [data-pptx-animation], [data-pptx-shape], [data-pptx-text]",
    );
    const htmlSha = hasMotion
      ? doc.querySelector<HTMLScriptElement>(
          "script[data-thumbnails][data-version]",
        )?.dataset.version
      : undefined;
    if (hasMotion && !htmlSha)
      throw new Error("Reload the deck to export its animation instructions.");
    return { blob, htmlSha };
  } finally {
    style.remove();
    backgrounds.forEach((background) => background.remove());
    slides.forEach((slide, index) => {
      const { style, hidden } = previous[index];
      if (style === null) slide.removeAttribute("style");
      else slide.setAttribute("style", style);
      if (hidden !== null) slide.setAttribute("hidden", hidden);
    });
  }
}
