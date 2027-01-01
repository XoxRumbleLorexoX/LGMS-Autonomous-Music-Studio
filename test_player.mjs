import test from "node:test";
import assert from "node:assert/strict";
import {runInNewContext} from "node:vm";
import {readFileSync} from "node:fs";

test("player switches position, pauses and handles playback failure", () => {
  const nodes = {}, audio = [];
  const document = {getElementById(id) {
    return nodes[id] ??= {setAttribute(k,v){this[k]=v}};
  }};
  class Audio {
    constructor(src) {
      this.src=src; this.duration=30; this.currentTime=0; this.paused=true;
      audio.push(this);
    }
    addEventListener(key,fn){this[key+"Handler"]=fn}
    async play(){this.paused=false;this.playHandler()}
    pause(){this.paused=true;this.pauseHandler()}
  }
  const script=readFileSync("listen.html","utf8").split("<script>")[1].split("</script>")[0];
  runInNewContext(script,{document,Audio});
  nodes.toggle.onclick();
  nodes.pos.value="12.5";
  nodes.pos.oninput({target:nodes.pos});
  nodes.b.onclick();
  assert.equal(audio[0].paused,true);
  assert.equal(audio[1].paused,false);
  assert.equal(audio[1].currentTime,12.5);
  assert.equal(nodes.b["aria-pressed"],"true");
  nodes.toggle.onclick();
  assert.equal(audio[1].paused,true);
  audio[0].onerror();
  assert.match(nodes.msg.textContent,/Open A.wav/);
});
