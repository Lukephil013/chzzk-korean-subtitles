class KoreanCaptionPcmProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.targetSampleRate = options.processorOptions?.targetSampleRate || 16000;
    this.packetSamples = options.processorOptions?.packetSamples || 3200;
    this.ratio = sampleRate / this.targetSampleRate;
    this.nextPosition = 0;
    this.pending = [];
  }

  process(inputs, outputs) {
    const channels = inputs[0];
    const output = outputs[0]?.[0];
    if (output) output.fill(0);
    if (!channels?.length || channels[0].length === 0) return true;

    const frameCount = channels[0].length;
    let position = this.nextPosition;

    while (position < frameCount) {
      const index = Math.min(frameCount - 1, Math.floor(position));
      let mono = 0;
      for (const channel of channels) mono += channel[index] || 0;
      mono /= channels.length;
      this.pending.push(Math.max(-1, Math.min(1, mono)));
      position += this.ratio;
    }
    this.nextPosition = position - frameCount;

    while (this.pending.length >= this.packetSamples) {
      const packet = this.pending.splice(0, this.packetSamples);
      const pcm = new Int16Array(packet.length);
      for (let i = 0; i < packet.length; i += 1) {
        pcm[i] = packet[i] < 0 ? packet[i] * 32768 : packet[i] * 32767;
      }
      this.port.postMessage(pcm.buffer, [pcm.buffer]);
    }

    return true;
  }
}

registerProcessor("korean-caption-pcm", KoreanCaptionPcmProcessor);
