const fs = require("node:fs");
const path = require("node:path");

async function main() {
  const {createWorker, OEM, PSM} = require("tesseract.js");
  const langPath = path.join(path.dirname(require.resolve("@tesseract.js-data/tur")), "4.0.0_best_int");
  fs.accessSync(path.join(langPath, "tur.traineddata.gz"), fs.constants.R_OK);
  const worker = await createWorker("tur", OEM.LSTM_ONLY, {langPath, cacheMethod: "none"});
  try {
    const modes = {"--sparse": PSM.SPARSE_TEXT, "--word": PSM.SINGLE_WORD, "--line": PSM.SINGLE_LINE};
    const mode = modes[process.argv[2]];
    if (mode !== undefined) {
      await worker.setParameters({tessedit_pageseg_mode: mode});
    }
    const {data} = await worker.recognize(fs.readFileSync(0), {}, {text: false, blocks: true});
    const lines = [];
    for (const block of data.blocks || []) {
      for (const paragraph of block.paragraphs) {
        for (const line of paragraph.lines) {
          const words = line.words.filter((word) => word.text.trim()).map((word) => {
            const {x0, y0, x1, y1} = word.bbox;
            return {text: word.text.trim(), box: [x0, y0, x1, y1], confidence: word.confidence};
          });
          if (words.length) lines.push(words);
          if (lines.length >= 2000) break;
        }
        if (lines.length >= 2000) break;
      }
      if (lines.length >= 2000) break;
    }
    process.stdout.write(JSON.stringify(lines));
  } finally {
    await worker.terminate();
  }
}

main().catch(() => { process.exitCode = 1; });

