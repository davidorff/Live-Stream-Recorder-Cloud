var __create = Object.create;
var __defProp = Object.defineProperty;
var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
var __getOwnPropNames = Object.getOwnPropertyNames;
var __getProtoOf = Object.getPrototypeOf;
var __hasOwnProp = Object.prototype.hasOwnProperty;
var __commonJS = (cb, mod) => function __require() {
  return mod || (0, cb[__getOwnPropNames(cb)[0]])((mod = { exports: {} }).exports, mod), mod.exports;
};
var __copyProps = (to, from, except, desc) => {
  if (from && typeof from === "object" || typeof from === "function") {
    for (let key of __getOwnPropNames(from))
      if (!__hasOwnProp.call(to, key) && key !== except)
        __defProp(to, key, { get: () => from[key], enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable });
  }
  return to;
};
var __toESM = (mod, isNodeMode, target) => (target = mod != null ? __create(__getProtoOf(mod)) : {}, __copyProps(
  // If the importer is in node compatibility mode or this is not an ESM
  // file that has been converted to a CommonJS file using a Babel-
  // compatible transform (i.e. "__esModule" has not been set), then set
  // "default" to the CommonJS "module.exports" for node compatibility.
  isNodeMode || !mod || !mod.__esModule ? __defProp(target, "default", { value: mod, enumerable: true }) : target,
  mod
));

// node_modules/mux.js/es/utils/stream.js
var require_stream = __commonJS({
  "node_modules/mux.js/es/utils/stream.js"(exports, module) {
    "use strict";
    var Stream = function Stream2() {
      this.init = function() {
        var listeners = {};
        this.on = function(type, listener) {
          if (!listeners[type]) {
            listeners[type] = [];
          }
          listeners[type] = listeners[type].concat(listener);
        };
        this.off = function(type, listener) {
          var index;
          if (!listeners[type]) {
            return false;
          }
          index = listeners[type].indexOf(listener);
          listeners[type] = listeners[type].slice();
          listeners[type].splice(index, 1);
          return index > -1;
        };
        this.trigger = function(type) {
          var callbacks, i, length, args;
          callbacks = listeners[type];
          if (!callbacks) {
            return;
          }
          if (arguments.length === 2) {
            length = callbacks.length;
            for (i = 0; i < length; ++i) {
              callbacks[i].call(this, arguments[1]);
            }
          } else {
            args = [];
            i = arguments.length;
            for (i = 1; i < arguments.length; ++i) {
              args.push(arguments[i]);
            }
            length = callbacks.length;
            for (i = 0; i < length; ++i) {
              callbacks[i].apply(this, args);
            }
          }
        };
        this.dispose = function() {
          listeners = {};
        };
      };
    };
    Stream.prototype.pipe = function(destination) {
      this.on("data", function(data) {
        destination.push(data);
      });
      this.on("done", function(flushSource) {
        destination.flush(flushSource);
      });
      this.on("partialdone", function(flushSource) {
        destination.partialFlush(flushSource);
      });
      this.on("endedtimeline", function(flushSource) {
        destination.endTimeline(flushSource);
      });
      this.on("reset", function(flushSource) {
        destination.reset(flushSource);
      });
      return destination;
    };
    Stream.prototype.push = function(data) {
      this.trigger("data", data);
    };
    Stream.prototype.flush = function(flushSource) {
      this.trigger("done", flushSource);
    };
    Stream.prototype.partialFlush = function(flushSource) {
      this.trigger("partialdone", flushSource);
    };
    Stream.prototype.endTimeline = function(flushSource) {
      this.trigger("endedtimeline", flushSource);
    };
    Stream.prototype.reset = function(flushSource) {
      this.trigger("reset", flushSource);
    };
    module.exports = Stream;
  }
});

// node_modules/mux.js/es/utils/clock.js
var require_clock = __commonJS({
  "node_modules/mux.js/es/utils/clock.js"(exports, module) {
    var ONE_SECOND_IN_TS = 9e4;
    var secondsToVideoTs;
    var secondsToAudioTs;
    var videoTsToSeconds;
    var audioTsToSeconds;
    var audioTsToVideoTs;
    var videoTsToAudioTs;
    var metadataTsToSeconds;
    secondsToVideoTs = function secondsToVideoTs2(seconds) {
      return seconds * ONE_SECOND_IN_TS;
    };
    secondsToAudioTs = function secondsToAudioTs2(seconds, sampleRate) {
      return seconds * sampleRate;
    };
    videoTsToSeconds = function videoTsToSeconds2(timestamp) {
      return timestamp / ONE_SECOND_IN_TS;
    };
    audioTsToSeconds = function audioTsToSeconds2(timestamp, sampleRate) {
      return timestamp / sampleRate;
    };
    audioTsToVideoTs = function audioTsToVideoTs2(timestamp, sampleRate) {
      return secondsToVideoTs(audioTsToSeconds(timestamp, sampleRate));
    };
    videoTsToAudioTs = function videoTsToAudioTs2(timestamp, sampleRate) {
      return secondsToAudioTs(videoTsToSeconds(timestamp), sampleRate);
    };
    metadataTsToSeconds = function metadataTsToSeconds2(timestamp, timelineStartPts, keepOriginalTimestamps) {
      return videoTsToSeconds(keepOriginalTimestamps ? timestamp : timestamp - timelineStartPts);
    };
    module.exports = {
      ONE_SECOND_IN_TS,
      secondsToVideoTs,
      secondsToAudioTs,
      videoTsToSeconds,
      audioTsToSeconds,
      audioTsToVideoTs,
      videoTsToAudioTs,
      metadataTsToSeconds
    };
  }
});

// node_modules/mux.js/es/codecs/adts.js
var require_adts = __commonJS({
  "node_modules/mux.js/es/codecs/adts.js"(exports, module) {
    "use strict";
    var Stream = require_stream();
    var ONE_SECOND_IN_TS = require_clock().ONE_SECOND_IN_TS;
    var _AdtsStream;
    var ADTS_SAMPLING_FREQUENCIES = [96e3, 88200, 64e3, 48e3, 44100, 32e3, 24e3, 22050, 16e3, 12e3, 11025, 8e3, 7350];
    _AdtsStream = function AdtsStream(handlePartialSegments) {
      var buffer, frameNum = 0;
      _AdtsStream.prototype.init.call(this);
      this.skipWarn_ = function(start, end) {
        this.trigger("log", {
          level: "warn",
          message: "adts skiping bytes " + start + " to " + end + " in frame " + frameNum + " outside syncword"
        });
      };
      this.push = function(packet) {
        var i = 0, frameLength, protectionSkipBytes, frameEnd, oldBuffer, sampleCount, adtsFrameDuration;
        if (!handlePartialSegments) {
          frameNum = 0;
        }
        if (packet.type !== "audio") {
          return;
        }
        if (buffer && buffer.length) {
          oldBuffer = buffer;
          buffer = new Uint8Array(oldBuffer.byteLength + packet.data.byteLength);
          buffer.set(oldBuffer);
          buffer.set(packet.data, oldBuffer.byteLength);
        } else {
          buffer = packet.data;
        }
        var skip;
        while (i + 7 < buffer.length) {
          if (buffer[i] !== 255 || (buffer[i + 1] & 246) !== 240) {
            if (typeof skip !== "number") {
              skip = i;
            }
            i++;
            continue;
          }
          if (typeof skip === "number") {
            this.skipWarn_(skip, i);
            skip = null;
          }
          protectionSkipBytes = (~buffer[i + 1] & 1) * 2;
          frameLength = (buffer[i + 3] & 3) << 11 | buffer[i + 4] << 3 | (buffer[i + 5] & 224) >> 5;
          sampleCount = ((buffer[i + 6] & 3) + 1) * 1024;
          adtsFrameDuration = sampleCount * ONE_SECOND_IN_TS / ADTS_SAMPLING_FREQUENCIES[(buffer[i + 2] & 60) >>> 2];
          if (buffer.byteLength - i < frameLength) {
            break;
          }
          this.trigger("data", {
            pts: packet.pts + frameNum * adtsFrameDuration,
            dts: packet.dts + frameNum * adtsFrameDuration,
            sampleCount,
            audioobjecttype: (buffer[i + 2] >>> 6 & 3) + 1,
            channelcount: (buffer[i + 2] & 1) << 2 | (buffer[i + 3] & 192) >>> 6,
            samplerate: ADTS_SAMPLING_FREQUENCIES[(buffer[i + 2] & 60) >>> 2],
            samplingfrequencyindex: (buffer[i + 2] & 60) >>> 2,
            // assume ISO/IEC 14496-12 AudioSampleEntry default of 16
            samplesize: 16,
            // data is the frame without it's header
            data: buffer.subarray(i + 7 + protectionSkipBytes, i + frameLength)
          });
          frameNum++;
          i += frameLength;
        }
        if (typeof skip === "number") {
          this.skipWarn_(skip, i);
          skip = null;
        }
        buffer = buffer.subarray(i);
      };
      this.flush = function() {
        frameNum = 0;
        this.trigger("done");
      };
      this.reset = function() {
        buffer = void 0;
        this.trigger("reset");
      };
      this.endTimeline = function() {
        buffer = void 0;
        this.trigger("endedtimeline");
      };
    };
    _AdtsStream.prototype = new Stream();
    module.exports = _AdtsStream;
  }
});

// node_modules/mux.js/es/utils/exp-golomb.js
var require_exp_golomb = __commonJS({
  "node_modules/mux.js/es/utils/exp-golomb.js"(exports, module) {
    "use strict";
    var ExpGolomb;
    ExpGolomb = function ExpGolomb2(workingData) {
      var workingBytesAvailable = workingData.byteLength, workingWord = 0, workingBitsAvailable = 0;
      this.length = function() {
        return 8 * workingBytesAvailable;
      };
      this.bitsAvailable = function() {
        return 8 * workingBytesAvailable + workingBitsAvailable;
      };
      this.loadWord = function() {
        var position = workingData.byteLength - workingBytesAvailable, workingBytes = new Uint8Array(4), availableBytes = Math.min(4, workingBytesAvailable);
        if (availableBytes === 0) {
          throw new Error("no bytes available");
        }
        workingBytes.set(workingData.subarray(position, position + availableBytes));
        workingWord = new DataView(workingBytes.buffer).getUint32(0);
        workingBitsAvailable = availableBytes * 8;
        workingBytesAvailable -= availableBytes;
      };
      this.skipBits = function(count) {
        var skipBytes;
        if (workingBitsAvailable > count) {
          workingWord <<= count;
          workingBitsAvailable -= count;
        } else {
          count -= workingBitsAvailable;
          skipBytes = Math.floor(count / 8);
          count -= skipBytes * 8;
          workingBytesAvailable -= skipBytes;
          this.loadWord();
          workingWord <<= count;
          workingBitsAvailable -= count;
        }
      };
      this.readBits = function(size) {
        var bits = Math.min(workingBitsAvailable, size), valu = workingWord >>> 32 - bits;
        workingBitsAvailable -= bits;
        if (workingBitsAvailable > 0) {
          workingWord <<= bits;
        } else if (workingBytesAvailable > 0) {
          this.loadWord();
        }
        bits = size - bits;
        if (bits > 0) {
          return valu << bits | this.readBits(bits);
        }
        return valu;
      };
      this.skipLeadingZeros = function() {
        var leadingZeroCount;
        for (leadingZeroCount = 0; leadingZeroCount < workingBitsAvailable; ++leadingZeroCount) {
          if ((workingWord & 2147483648 >>> leadingZeroCount) !== 0) {
            workingWord <<= leadingZeroCount;
            workingBitsAvailable -= leadingZeroCount;
            return leadingZeroCount;
          }
        }
        this.loadWord();
        return leadingZeroCount + this.skipLeadingZeros();
      };
      this.skipUnsignedExpGolomb = function() {
        this.skipBits(1 + this.skipLeadingZeros());
      };
      this.skipExpGolomb = function() {
        this.skipBits(1 + this.skipLeadingZeros());
      };
      this.readUnsignedExpGolomb = function() {
        var clz = this.skipLeadingZeros();
        return this.readBits(clz + 1) - 1;
      };
      this.readExpGolomb = function() {
        var valu = this.readUnsignedExpGolomb();
        if (1 & valu) {
          return 1 + valu >>> 1;
        }
        return -1 * (valu >>> 1);
      };
      this.readBoolean = function() {
        return this.readBits(1) === 1;
      };
      this.readUnsignedByte = function() {
        return this.readBits(8);
      };
      this.loadWord();
    };
    module.exports = ExpGolomb;
  }
});

// node_modules/mux.js/es/codecs/h264.js
var require_h264 = __commonJS({
  "node_modules/mux.js/es/codecs/h264.js"(exports, module) {
    "use strict";
    var Stream = require_stream();
    var ExpGolomb = require_exp_golomb();
    var _H264Stream;
    var _NalByteStream;
    var PROFILES_WITH_OPTIONAL_SPS_DATA;
    _NalByteStream = function NalByteStream() {
      var syncPoint = 0, i, buffer;
      _NalByteStream.prototype.init.call(this);
      this.push = function(data) {
        var swapBuffer;
        if (!buffer) {
          buffer = data.data;
        } else {
          swapBuffer = new Uint8Array(buffer.byteLength + data.data.byteLength);
          swapBuffer.set(buffer);
          swapBuffer.set(data.data, buffer.byteLength);
          buffer = swapBuffer;
        }
        var len = buffer.byteLength;
        for (; syncPoint < len - 3; syncPoint++) {
          if (buffer[syncPoint + 2] === 1) {
            i = syncPoint + 5;
            break;
          }
        }
        while (i < len) {
          switch (buffer[i]) {
            case 0:
              if (buffer[i - 1] !== 0) {
                i += 2;
                break;
              } else if (buffer[i - 2] !== 0) {
                i++;
                break;
              }
              if (syncPoint + 3 !== i - 2) {
                this.trigger("data", buffer.subarray(syncPoint + 3, i - 2));
              }
              do {
                i++;
              } while (buffer[i] !== 1 && i < len);
              syncPoint = i - 2;
              i += 3;
              break;
            case 1:
              if (buffer[i - 1] !== 0 || buffer[i - 2] !== 0) {
                i += 3;
                break;
              }
              this.trigger("data", buffer.subarray(syncPoint + 3, i - 2));
              syncPoint = i - 2;
              i += 3;
              break;
            default:
              i += 3;
              break;
          }
        }
        buffer = buffer.subarray(syncPoint);
        i -= syncPoint;
        syncPoint = 0;
      };
      this.reset = function() {
        buffer = null;
        syncPoint = 0;
        this.trigger("reset");
      };
      this.flush = function() {
        if (buffer && buffer.byteLength > 3) {
          this.trigger("data", buffer.subarray(syncPoint + 3));
        }
        buffer = null;
        syncPoint = 0;
        this.trigger("done");
      };
      this.endTimeline = function() {
        this.flush();
        this.trigger("endedtimeline");
      };
    };
    _NalByteStream.prototype = new Stream();
    PROFILES_WITH_OPTIONAL_SPS_DATA = {
      100: true,
      110: true,
      122: true,
      244: true,
      44: true,
      83: true,
      86: true,
      118: true,
      128: true,
      // TODO: the three profiles below don't
      // appear to have sps data in the specificiation anymore?
      138: true,
      139: true,
      134: true
    };
    _H264Stream = function H264Stream() {
      var nalByteStream = new _NalByteStream(), self2, trackId, currentPts, currentDts, discardEmulationPreventionBytes, readSequenceParameterSet, skipScalingList;
      _H264Stream.prototype.init.call(this);
      self2 = this;
      this.push = function(packet) {
        if (packet.type !== "video") {
          return;
        }
        trackId = packet.trackId;
        currentPts = packet.pts;
        currentDts = packet.dts;
        nalByteStream.push(packet);
      };
      nalByteStream.on("data", function(data) {
        var event = {
          trackId,
          pts: currentPts,
          dts: currentDts,
          data,
          nalUnitTypeCode: data[0] & 31
        };
        switch (event.nalUnitTypeCode) {
          case 5:
            event.nalUnitType = "slice_layer_without_partitioning_rbsp_idr";
            break;
          case 6:
            event.nalUnitType = "sei_rbsp";
            event.escapedRBSP = discardEmulationPreventionBytes(data.subarray(1));
            break;
          case 7:
            event.nalUnitType = "seq_parameter_set_rbsp";
            event.escapedRBSP = discardEmulationPreventionBytes(data.subarray(1));
            event.config = readSequenceParameterSet(event.escapedRBSP);
            break;
          case 8:
            event.nalUnitType = "pic_parameter_set_rbsp";
            break;
          case 9:
            event.nalUnitType = "access_unit_delimiter_rbsp";
            break;
          default:
            break;
        }
        self2.trigger("data", event);
      });
      nalByteStream.on("done", function() {
        self2.trigger("done");
      });
      nalByteStream.on("partialdone", function() {
        self2.trigger("partialdone");
      });
      nalByteStream.on("reset", function() {
        self2.trigger("reset");
      });
      nalByteStream.on("endedtimeline", function() {
        self2.trigger("endedtimeline");
      });
      this.flush = function() {
        nalByteStream.flush();
      };
      this.partialFlush = function() {
        nalByteStream.partialFlush();
      };
      this.reset = function() {
        nalByteStream.reset();
      };
      this.endTimeline = function() {
        nalByteStream.endTimeline();
      };
      skipScalingList = function skipScalingList2(count, expGolombDecoder) {
        var lastScale = 8, nextScale = 8, j, deltaScale;
        for (j = 0; j < count; j++) {
          if (nextScale !== 0) {
            deltaScale = expGolombDecoder.readExpGolomb();
            nextScale = (lastScale + deltaScale + 256) % 256;
          }
          lastScale = nextScale === 0 ? lastScale : nextScale;
        }
      };
      discardEmulationPreventionBytes = function discardEmulationPreventionBytes2(data) {
        var length = data.byteLength, emulationPreventionBytesPositions = [], i = 1, newLength, newData;
        while (i < length - 2) {
          if (data[i] === 0 && data[i + 1] === 0 && data[i + 2] === 3) {
            emulationPreventionBytesPositions.push(i + 2);
            i += 2;
          } else {
            i++;
          }
        }
        if (emulationPreventionBytesPositions.length === 0) {
          return data;
        }
        newLength = length - emulationPreventionBytesPositions.length;
        newData = new Uint8Array(newLength);
        var sourceIndex = 0;
        for (i = 0; i < newLength; sourceIndex++, i++) {
          if (sourceIndex === emulationPreventionBytesPositions[0]) {
            sourceIndex++;
            emulationPreventionBytesPositions.shift();
          }
          newData[i] = data[sourceIndex];
        }
        return newData;
      };
      readSequenceParameterSet = function readSequenceParameterSet2(data) {
        var frameCropLeftOffset = 0, frameCropRightOffset = 0, frameCropTopOffset = 0, frameCropBottomOffset = 0, sarScale = 1, expGolombDecoder, profileIdc, levelIdc, profileCompatibility, chromaFormatIdc, picOrderCntType, numRefFramesInPicOrderCntCycle, picWidthInMbsMinus1, picHeightInMapUnitsMinus1, frameMbsOnlyFlag, scalingListCount, sarRatio = [1, 1], aspectRatioIdc, i;
        expGolombDecoder = new ExpGolomb(data);
        profileIdc = expGolombDecoder.readUnsignedByte();
        profileCompatibility = expGolombDecoder.readUnsignedByte();
        levelIdc = expGolombDecoder.readUnsignedByte();
        expGolombDecoder.skipUnsignedExpGolomb();
        if (PROFILES_WITH_OPTIONAL_SPS_DATA[profileIdc]) {
          chromaFormatIdc = expGolombDecoder.readUnsignedExpGolomb();
          if (chromaFormatIdc === 3) {
            expGolombDecoder.skipBits(1);
          }
          expGolombDecoder.skipUnsignedExpGolomb();
          expGolombDecoder.skipUnsignedExpGolomb();
          expGolombDecoder.skipBits(1);
          if (expGolombDecoder.readBoolean()) {
            scalingListCount = chromaFormatIdc !== 3 ? 8 : 12;
            for (i = 0; i < scalingListCount; i++) {
              if (expGolombDecoder.readBoolean()) {
                if (i < 6) {
                  skipScalingList(16, expGolombDecoder);
                } else {
                  skipScalingList(64, expGolombDecoder);
                }
              }
            }
          }
        }
        expGolombDecoder.skipUnsignedExpGolomb();
        picOrderCntType = expGolombDecoder.readUnsignedExpGolomb();
        if (picOrderCntType === 0) {
          expGolombDecoder.readUnsignedExpGolomb();
        } else if (picOrderCntType === 1) {
          expGolombDecoder.skipBits(1);
          expGolombDecoder.skipExpGolomb();
          expGolombDecoder.skipExpGolomb();
          numRefFramesInPicOrderCntCycle = expGolombDecoder.readUnsignedExpGolomb();
          for (i = 0; i < numRefFramesInPicOrderCntCycle; i++) {
            expGolombDecoder.skipExpGolomb();
          }
        }
        expGolombDecoder.skipUnsignedExpGolomb();
        expGolombDecoder.skipBits(1);
        picWidthInMbsMinus1 = expGolombDecoder.readUnsignedExpGolomb();
        picHeightInMapUnitsMinus1 = expGolombDecoder.readUnsignedExpGolomb();
        frameMbsOnlyFlag = expGolombDecoder.readBits(1);
        if (frameMbsOnlyFlag === 0) {
          expGolombDecoder.skipBits(1);
        }
        expGolombDecoder.skipBits(1);
        if (expGolombDecoder.readBoolean()) {
          frameCropLeftOffset = expGolombDecoder.readUnsignedExpGolomb();
          frameCropRightOffset = expGolombDecoder.readUnsignedExpGolomb();
          frameCropTopOffset = expGolombDecoder.readUnsignedExpGolomb();
          frameCropBottomOffset = expGolombDecoder.readUnsignedExpGolomb();
        }
        if (expGolombDecoder.readBoolean()) {
          if (expGolombDecoder.readBoolean()) {
            aspectRatioIdc = expGolombDecoder.readUnsignedByte();
            switch (aspectRatioIdc) {
              case 1:
                sarRatio = [1, 1];
                break;
              case 2:
                sarRatio = [12, 11];
                break;
              case 3:
                sarRatio = [10, 11];
                break;
              case 4:
                sarRatio = [16, 11];
                break;
              case 5:
                sarRatio = [40, 33];
                break;
              case 6:
                sarRatio = [24, 11];
                break;
              case 7:
                sarRatio = [20, 11];
                break;
              case 8:
                sarRatio = [32, 11];
                break;
              case 9:
                sarRatio = [80, 33];
                break;
              case 10:
                sarRatio = [18, 11];
                break;
              case 11:
                sarRatio = [15, 11];
                break;
              case 12:
                sarRatio = [64, 33];
                break;
              case 13:
                sarRatio = [160, 99];
                break;
              case 14:
                sarRatio = [4, 3];
                break;
              case 15:
                sarRatio = [3, 2];
                break;
              case 16:
                sarRatio = [2, 1];
                break;
              case 255: {
                sarRatio = [expGolombDecoder.readUnsignedByte() << 8 | expGolombDecoder.readUnsignedByte(), expGolombDecoder.readUnsignedByte() << 8 | expGolombDecoder.readUnsignedByte()];
                break;
              }
            }
            if (sarRatio) {
              sarScale = sarRatio[0] / sarRatio[1];
            }
          }
        }
        return {
          profileIdc,
          levelIdc,
          profileCompatibility,
          width: (picWidthInMbsMinus1 + 1) * 16 - frameCropLeftOffset * 2 - frameCropRightOffset * 2,
          height: (2 - frameMbsOnlyFlag) * (picHeightInMapUnitsMinus1 + 1) * 16 - frameCropTopOffset * 2 - frameCropBottomOffset * 2,
          // sar is sample aspect ratio
          sarRatio
        };
      };
    };
    _H264Stream.prototype = new Stream();
    module.exports = {
      H264Stream: _H264Stream,
      NalByteStream: _NalByteStream
    };
  }
});

// node_modules/mux.js/es/codecs/index.js
var require_codecs = __commonJS({
  "node_modules/mux.js/es/codecs/index.js"(exports, module) {
    module.exports = {
      Adts: require_adts(),
      h264: require_h264()
    };
  }
});

// node_modules/mux.js/es/utils/numbers.js
var require_numbers = __commonJS({
  "node_modules/mux.js/es/utils/numbers.js"(exports, module) {
    var MAX_UINT32 = Math.pow(2, 32);
    var getUint64 = function getUint642(uint8) {
      var dv = new DataView(uint8.buffer, uint8.byteOffset, uint8.byteLength);
      var value;
      if (dv.getBigUint64) {
        value = dv.getBigUint64(0);
        if (value < Number.MAX_SAFE_INTEGER) {
          return Number(value);
        }
        return value;
      }
      return dv.getUint32(0) * MAX_UINT32 + dv.getUint32(4);
    };
    module.exports = {
      getUint64,
      MAX_UINT32
    };
  }
});

// node_modules/mux.js/es/mp4/mp4-generator.js
var require_mp4_generator = __commonJS({
  "node_modules/mux.js/es/mp4/mp4-generator.js"(exports, module) {
    "use strict";
    var MAX_UINT32 = require_numbers().MAX_UINT32;
    var box;
    var dinf;
    var esds;
    var ftyp;
    var mdat;
    var mfhd;
    var minf;
    var moof;
    var moov;
    var mvex;
    var mvhd;
    var trak;
    var tkhd;
    var mdia;
    var mdhd;
    var hdlr;
    var sdtp;
    var stbl;
    var stsd;
    var traf;
    var trex;
    var trun;
    var types;
    var MAJOR_BRAND;
    var MINOR_VERSION;
    var AVC1_BRAND;
    var VIDEO_HDLR;
    var AUDIO_HDLR;
    var HDLR_TYPES;
    var VMHD;
    var SMHD;
    var DREF;
    var STCO;
    var STSC;
    var STSZ;
    var STTS;
    (function() {
      var i;
      types = {
        avc1: [],
        // codingname
        avcC: [],
        btrt: [],
        dinf: [],
        dref: [],
        esds: [],
        ftyp: [],
        hdlr: [],
        mdat: [],
        mdhd: [],
        mdia: [],
        mfhd: [],
        minf: [],
        moof: [],
        moov: [],
        mp4a: [],
        // codingname
        mvex: [],
        mvhd: [],
        pasp: [],
        sdtp: [],
        smhd: [],
        stbl: [],
        stco: [],
        stsc: [],
        stsd: [],
        stsz: [],
        stts: [],
        styp: [],
        tfdt: [],
        tfhd: [],
        traf: [],
        trak: [],
        trun: [],
        trex: [],
        tkhd: [],
        vmhd: []
      };
      if (typeof Uint8Array === "undefined") {
        return;
      }
      for (i in types) {
        if (types.hasOwnProperty(i)) {
          types[i] = [i.charCodeAt(0), i.charCodeAt(1), i.charCodeAt(2), i.charCodeAt(3)];
        }
      }
      MAJOR_BRAND = new Uint8Array(["i".charCodeAt(0), "s".charCodeAt(0), "o".charCodeAt(0), "m".charCodeAt(0)]);
      AVC1_BRAND = new Uint8Array(["a".charCodeAt(0), "v".charCodeAt(0), "c".charCodeAt(0), "1".charCodeAt(0)]);
      MINOR_VERSION = new Uint8Array([0, 0, 0, 1]);
      VIDEO_HDLR = new Uint8Array([
        0,
        // version 0
        0,
        0,
        0,
        // flags
        0,
        0,
        0,
        0,
        // pre_defined
        118,
        105,
        100,
        101,
        // handler_type: 'vide'
        0,
        0,
        0,
        0,
        // reserved
        0,
        0,
        0,
        0,
        // reserved
        0,
        0,
        0,
        0,
        // reserved
        86,
        105,
        100,
        101,
        111,
        72,
        97,
        110,
        100,
        108,
        101,
        114,
        0
        // name: 'VideoHandler'
      ]);
      AUDIO_HDLR = new Uint8Array([
        0,
        // version 0
        0,
        0,
        0,
        // flags
        0,
        0,
        0,
        0,
        // pre_defined
        115,
        111,
        117,
        110,
        // handler_type: 'soun'
        0,
        0,
        0,
        0,
        // reserved
        0,
        0,
        0,
        0,
        // reserved
        0,
        0,
        0,
        0,
        // reserved
        83,
        111,
        117,
        110,
        100,
        72,
        97,
        110,
        100,
        108,
        101,
        114,
        0
        // name: 'SoundHandler'
      ]);
      HDLR_TYPES = {
        video: VIDEO_HDLR,
        audio: AUDIO_HDLR
      };
      DREF = new Uint8Array([
        0,
        // version 0
        0,
        0,
        0,
        // flags
        0,
        0,
        0,
        1,
        // entry_count
        0,
        0,
        0,
        12,
        // entry_size
        117,
        114,
        108,
        32,
        // 'url' type
        0,
        // version 0
        0,
        0,
        1
        // entry_flags
      ]);
      SMHD = new Uint8Array([
        0,
        // version
        0,
        0,
        0,
        // flags
        0,
        0,
        // balance, 0 means centered
        0,
        0
        // reserved
      ]);
      STCO = new Uint8Array([
        0,
        // version
        0,
        0,
        0,
        // flags
        0,
        0,
        0,
        0
        // entry_count
      ]);
      STSC = STCO;
      STSZ = new Uint8Array([
        0,
        // version
        0,
        0,
        0,
        // flags
        0,
        0,
        0,
        0,
        // sample_size
        0,
        0,
        0,
        0
        // sample_count
      ]);
      STTS = STCO;
      VMHD = new Uint8Array([
        0,
        // version
        0,
        0,
        1,
        // flags
        0,
        0,
        // graphicsmode
        0,
        0,
        0,
        0,
        0,
        0
        // opcolor
      ]);
    })();
    box = function box2(type) {
      var payload = [], size = 0, i, result, view;
      for (i = 1; i < arguments.length; i++) {
        payload.push(arguments[i]);
      }
      i = payload.length;
      while (i--) {
        size += payload[i].byteLength;
      }
      result = new Uint8Array(size + 8);
      view = new DataView(result.buffer, result.byteOffset, result.byteLength);
      view.setUint32(0, result.byteLength);
      result.set(type, 4);
      for (i = 0, size = 8; i < payload.length; i++) {
        result.set(payload[i], size);
        size += payload[i].byteLength;
      }
      return result;
    };
    dinf = function dinf2() {
      return box(types.dinf, box(types.dref, DREF));
    };
    esds = function esds2(track) {
      return box(types.esds, new Uint8Array([
        0,
        // version
        0,
        0,
        0,
        // flags
        // ES_Descriptor
        3,
        // tag, ES_DescrTag
        25,
        // length
        0,
        0,
        // ES_ID
        0,
        // streamDependenceFlag, URL_flag, reserved, streamPriority
        // DecoderConfigDescriptor
        4,
        // tag, DecoderConfigDescrTag
        17,
        // length
        64,
        // object type
        21,
        // streamType
        0,
        6,
        0,
        // bufferSizeDB
        0,
        0,
        218,
        192,
        // maxBitrate
        0,
        0,
        218,
        192,
        // avgBitrate
        // DecoderSpecificInfo
        5,
        // tag, DecoderSpecificInfoTag
        2,
        // length
        // ISO/IEC 14496-3, AudioSpecificConfig
        // for samplingFrequencyIndex see ISO/IEC 13818-7:2006, 8.1.3.2.2, Table 35
        track.audioobjecttype << 3 | track.samplingfrequencyindex >>> 1,
        track.samplingfrequencyindex << 7 | track.channelcount << 3,
        6,
        1,
        2
        // GASpecificConfig
      ]));
    };
    ftyp = function ftyp2() {
      return box(types.ftyp, MAJOR_BRAND, MINOR_VERSION, MAJOR_BRAND, AVC1_BRAND);
    };
    hdlr = function hdlr2(type) {
      return box(types.hdlr, HDLR_TYPES[type]);
    };
    mdat = function mdat2(data) {
      return box(types.mdat, data);
    };
    mdhd = function mdhd2(track) {
      var result = new Uint8Array([
        0,
        // version 0
        0,
        0,
        0,
        // flags
        0,
        0,
        0,
        2,
        // creation_time
        0,
        0,
        0,
        3,
        // modification_time
        0,
        1,
        95,
        144,
        // timescale, 90,000 "ticks" per second
        track.duration >>> 24 & 255,
        track.duration >>> 16 & 255,
        track.duration >>> 8 & 255,
        track.duration & 255,
        // duration
        85,
        196,
        // 'und' language (undetermined)
        0,
        0
      ]);
      if (track.samplerate) {
        result[12] = track.samplerate >>> 24 & 255;
        result[13] = track.samplerate >>> 16 & 255;
        result[14] = track.samplerate >>> 8 & 255;
        result[15] = track.samplerate & 255;
      }
      return box(types.mdhd, result);
    };
    mdia = function mdia2(track) {
      return box(types.mdia, mdhd(track), hdlr(track.type), minf(track));
    };
    mfhd = function mfhd2(sequenceNumber) {
      return box(types.mfhd, new Uint8Array([
        0,
        0,
        0,
        0,
        // flags
        (sequenceNumber & 4278190080) >> 24,
        (sequenceNumber & 16711680) >> 16,
        (sequenceNumber & 65280) >> 8,
        sequenceNumber & 255
        // sequence_number
      ]));
    };
    minf = function minf2(track) {
      return box(types.minf, track.type === "video" ? box(types.vmhd, VMHD) : box(types.smhd, SMHD), dinf(), stbl(track));
    };
    moof = function moof2(sequenceNumber, tracks) {
      var trackFragments = [], i = tracks.length;
      while (i--) {
        trackFragments[i] = traf(tracks[i]);
      }
      return box.apply(null, [types.moof, mfhd(sequenceNumber)].concat(trackFragments));
    };
    moov = function moov2(tracks) {
      var i = tracks.length, boxes = [];
      while (i--) {
        boxes[i] = trak(tracks[i]);
      }
      return box.apply(null, [types.moov, mvhd(4294967295)].concat(boxes).concat(mvex(tracks)));
    };
    mvex = function mvex2(tracks) {
      var i = tracks.length, boxes = [];
      while (i--) {
        boxes[i] = trex(tracks[i]);
      }
      return box.apply(null, [types.mvex].concat(boxes));
    };
    mvhd = function mvhd2(duration) {
      var bytes = new Uint8Array([
        0,
        // version 0
        0,
        0,
        0,
        // flags
        0,
        0,
        0,
        1,
        // creation_time
        0,
        0,
        0,
        2,
        // modification_time
        0,
        1,
        95,
        144,
        // timescale, 90,000 "ticks" per second
        (duration & 4278190080) >> 24,
        (duration & 16711680) >> 16,
        (duration & 65280) >> 8,
        duration & 255,
        // duration
        0,
        1,
        0,
        0,
        // 1.0 rate
        1,
        0,
        // 1.0 volume
        0,
        0,
        // reserved
        0,
        0,
        0,
        0,
        // reserved
        0,
        0,
        0,
        0,
        // reserved
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        64,
        0,
        0,
        0,
        // transformation: unity matrix
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        // pre_defined
        255,
        255,
        255,
        255
        // next_track_ID
      ]);
      return box(types.mvhd, bytes);
    };
    sdtp = function sdtp2(track) {
      var samples = track.samples || [], bytes = new Uint8Array(4 + samples.length), flags, i;
      for (i = 0; i < samples.length; i++) {
        flags = samples[i].flags;
        bytes[i + 4] = flags.dependsOn << 4 | flags.isDependedOn << 2 | flags.hasRedundancy;
      }
      return box(types.sdtp, bytes);
    };
    stbl = function stbl2(track) {
      return box(types.stbl, stsd(track), box(types.stts, STTS), box(types.stsc, STSC), box(types.stsz, STSZ), box(types.stco, STCO));
    };
    (function() {
      var videoSample, audioSample;
      stsd = function stsd2(track) {
        return box(types.stsd, new Uint8Array([
          0,
          // version 0
          0,
          0,
          0,
          // flags
          0,
          0,
          0,
          1
        ]), track.type === "video" ? videoSample(track) : audioSample(track));
      };
      videoSample = function videoSample2(track) {
        var sps = track.sps || [], pps = track.pps || [], sequenceParameterSets = [], pictureParameterSets = [], i, avc1Box;
        for (i = 0; i < sps.length; i++) {
          sequenceParameterSets.push((sps[i].byteLength & 65280) >>> 8);
          sequenceParameterSets.push(sps[i].byteLength & 255);
          sequenceParameterSets = sequenceParameterSets.concat(Array.prototype.slice.call(sps[i]));
        }
        for (i = 0; i < pps.length; i++) {
          pictureParameterSets.push((pps[i].byteLength & 65280) >>> 8);
          pictureParameterSets.push(pps[i].byteLength & 255);
          pictureParameterSets = pictureParameterSets.concat(Array.prototype.slice.call(pps[i]));
        }
        avc1Box = [types.avc1, new Uint8Array([
          0,
          0,
          0,
          0,
          0,
          0,
          // reserved
          0,
          1,
          // data_reference_index
          0,
          0,
          // pre_defined
          0,
          0,
          // reserved
          0,
          0,
          0,
          0,
          0,
          0,
          0,
          0,
          0,
          0,
          0,
          0,
          // pre_defined
          (track.width & 65280) >> 8,
          track.width & 255,
          // width
          (track.height & 65280) >> 8,
          track.height & 255,
          // height
          0,
          72,
          0,
          0,
          // horizresolution
          0,
          72,
          0,
          0,
          // vertresolution
          0,
          0,
          0,
          0,
          // reserved
          0,
          1,
          // frame_count
          19,
          118,
          105,
          100,
          101,
          111,
          106,
          115,
          45,
          99,
          111,
          110,
          116,
          114,
          105,
          98,
          45,
          104,
          108,
          115,
          0,
          0,
          0,
          0,
          0,
          0,
          0,
          0,
          0,
          0,
          0,
          0,
          // compressorname
          0,
          24,
          // depth = 24
          17,
          17
          // pre_defined = -1
        ]), box(types.avcC, new Uint8Array([
          1,
          // configurationVersion
          track.profileIdc,
          // AVCProfileIndication
          track.profileCompatibility,
          // profile_compatibility
          track.levelIdc,
          // AVCLevelIndication
          255
          // lengthSizeMinusOne, hard-coded to 4 bytes
        ].concat(
          [sps.length],
          // numOfSequenceParameterSets
          sequenceParameterSets,
          // "SPS"
          [pps.length],
          // numOfPictureParameterSets
          pictureParameterSets
          // "PPS"
        ))), box(types.btrt, new Uint8Array([
          0,
          28,
          156,
          128,
          // bufferSizeDB
          0,
          45,
          198,
          192,
          // maxBitrate
          0,
          45,
          198,
          192
          // avgBitrate
        ]))];
        if (track.sarRatio) {
          var hSpacing = track.sarRatio[0], vSpacing = track.sarRatio[1];
          avc1Box.push(box(types.pasp, new Uint8Array([(hSpacing & 4278190080) >> 24, (hSpacing & 16711680) >> 16, (hSpacing & 65280) >> 8, hSpacing & 255, (vSpacing & 4278190080) >> 24, (vSpacing & 16711680) >> 16, (vSpacing & 65280) >> 8, vSpacing & 255])));
        }
        return box.apply(null, avc1Box);
      };
      audioSample = function audioSample2(track) {
        return box(types.mp4a, new Uint8Array([
          // SampleEntry, ISO/IEC 14496-12
          0,
          0,
          0,
          0,
          0,
          0,
          // reserved
          0,
          1,
          // data_reference_index
          // AudioSampleEntry, ISO/IEC 14496-12
          0,
          0,
          0,
          0,
          // reserved
          0,
          0,
          0,
          0,
          // reserved
          (track.channelcount & 65280) >> 8,
          track.channelcount & 255,
          // channelcount
          (track.samplesize & 65280) >> 8,
          track.samplesize & 255,
          // samplesize
          0,
          0,
          // pre_defined
          0,
          0,
          // reserved
          (track.samplerate & 65280) >> 8,
          track.samplerate & 255,
          0,
          0
          // samplerate, 16.16
          // MP4AudioSampleEntry, ISO/IEC 14496-14
        ]), esds(track));
      };
    })();
    tkhd = function tkhd2(track) {
      var result = new Uint8Array([
        0,
        // version 0
        0,
        0,
        7,
        // flags
        0,
        0,
        0,
        0,
        // creation_time
        0,
        0,
        0,
        0,
        // modification_time
        (track.id & 4278190080) >> 24,
        (track.id & 16711680) >> 16,
        (track.id & 65280) >> 8,
        track.id & 255,
        // track_ID
        0,
        0,
        0,
        0,
        // reserved
        (track.duration & 4278190080) >> 24,
        (track.duration & 16711680) >> 16,
        (track.duration & 65280) >> 8,
        track.duration & 255,
        // duration
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        // reserved
        0,
        0,
        // layer
        0,
        0,
        // alternate_group
        1,
        0,
        // non-audio track volume
        0,
        0,
        // reserved
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        64,
        0,
        0,
        0,
        // transformation: unity matrix
        (track.width & 65280) >> 8,
        track.width & 255,
        0,
        0,
        // width
        (track.height & 65280) >> 8,
        track.height & 255,
        0,
        0
        // height
      ]);
      return box(types.tkhd, result);
    };
    traf = function traf2(track) {
      var trackFragmentHeader, trackFragmentDecodeTime, trackFragmentRun, sampleDependencyTable, dataOffset, upperWordBaseMediaDecodeTime, lowerWordBaseMediaDecodeTime;
      trackFragmentHeader = box(types.tfhd, new Uint8Array([
        0,
        // version 0
        0,
        0,
        58,
        // flags
        (track.id & 4278190080) >> 24,
        (track.id & 16711680) >> 16,
        (track.id & 65280) >> 8,
        track.id & 255,
        // track_ID
        0,
        0,
        0,
        1,
        // sample_description_index
        0,
        0,
        0,
        0,
        // default_sample_duration
        0,
        0,
        0,
        0,
        // default_sample_size
        0,
        0,
        0,
        0
        // default_sample_flags
      ]));
      upperWordBaseMediaDecodeTime = Math.floor(track.baseMediaDecodeTime / MAX_UINT32);
      lowerWordBaseMediaDecodeTime = Math.floor(track.baseMediaDecodeTime % MAX_UINT32);
      trackFragmentDecodeTime = box(types.tfdt, new Uint8Array([
        1,
        // version 1
        0,
        0,
        0,
        // flags
        // baseMediaDecodeTime
        upperWordBaseMediaDecodeTime >>> 24 & 255,
        upperWordBaseMediaDecodeTime >>> 16 & 255,
        upperWordBaseMediaDecodeTime >>> 8 & 255,
        upperWordBaseMediaDecodeTime & 255,
        lowerWordBaseMediaDecodeTime >>> 24 & 255,
        lowerWordBaseMediaDecodeTime >>> 16 & 255,
        lowerWordBaseMediaDecodeTime >>> 8 & 255,
        lowerWordBaseMediaDecodeTime & 255
      ]));
      dataOffset = 32 + // tfhd
      20 + // tfdt
      8 + // traf header
      16 + // mfhd
      8 + // moof header
      8;
      if (track.type === "audio") {
        trackFragmentRun = trun(track, dataOffset);
        return box(types.traf, trackFragmentHeader, trackFragmentDecodeTime, trackFragmentRun);
      }
      sampleDependencyTable = sdtp(track);
      trackFragmentRun = trun(track, sampleDependencyTable.length + dataOffset);
      return box(types.traf, trackFragmentHeader, trackFragmentDecodeTime, trackFragmentRun, sampleDependencyTable);
    };
    trak = function trak2(track) {
      track.duration = track.duration || 4294967295;
      return box(types.trak, tkhd(track), mdia(track));
    };
    trex = function trex2(track) {
      var result = new Uint8Array([
        0,
        // version 0
        0,
        0,
        0,
        // flags
        (track.id & 4278190080) >> 24,
        (track.id & 16711680) >> 16,
        (track.id & 65280) >> 8,
        track.id & 255,
        // track_ID
        0,
        0,
        0,
        1,
        // default_sample_description_index
        0,
        0,
        0,
        0,
        // default_sample_duration
        0,
        0,
        0,
        0,
        // default_sample_size
        0,
        1,
        0,
        1
        // default_sample_flags
      ]);
      if (track.type !== "video") {
        result[result.length - 1] = 0;
      }
      return box(types.trex, result);
    };
    (function() {
      var audioTrun, videoTrun, trunHeader;
      trunHeader = function trunHeader2(samples, offset) {
        var durationPresent = 0, sizePresent = 0, flagsPresent = 0, compositionTimeOffset = 0;
        if (samples.length) {
          if (samples[0].duration !== void 0) {
            durationPresent = 1;
          }
          if (samples[0].size !== void 0) {
            sizePresent = 2;
          }
          if (samples[0].flags !== void 0) {
            flagsPresent = 4;
          }
          if (samples[0].compositionTimeOffset !== void 0) {
            compositionTimeOffset = 8;
          }
        }
        return [
          0,
          // version 0
          0,
          durationPresent | sizePresent | flagsPresent | compositionTimeOffset,
          1,
          // flags
          (samples.length & 4278190080) >>> 24,
          (samples.length & 16711680) >>> 16,
          (samples.length & 65280) >>> 8,
          samples.length & 255,
          // sample_count
          (offset & 4278190080) >>> 24,
          (offset & 16711680) >>> 16,
          (offset & 65280) >>> 8,
          offset & 255
          // data_offset
        ];
      };
      videoTrun = function videoTrun2(track, offset) {
        var bytesOffest, bytes, header, samples, sample, i;
        samples = track.samples || [];
        offset += 8 + 12 + 16 * samples.length;
        header = trunHeader(samples, offset);
        bytes = new Uint8Array(header.length + samples.length * 16);
        bytes.set(header);
        bytesOffest = header.length;
        for (i = 0; i < samples.length; i++) {
          sample = samples[i];
          bytes[bytesOffest++] = (sample.duration & 4278190080) >>> 24;
          bytes[bytesOffest++] = (sample.duration & 16711680) >>> 16;
          bytes[bytesOffest++] = (sample.duration & 65280) >>> 8;
          bytes[bytesOffest++] = sample.duration & 255;
          bytes[bytesOffest++] = (sample.size & 4278190080) >>> 24;
          bytes[bytesOffest++] = (sample.size & 16711680) >>> 16;
          bytes[bytesOffest++] = (sample.size & 65280) >>> 8;
          bytes[bytesOffest++] = sample.size & 255;
          bytes[bytesOffest++] = sample.flags.isLeading << 2 | sample.flags.dependsOn;
          bytes[bytesOffest++] = sample.flags.isDependedOn << 6 | sample.flags.hasRedundancy << 4 | sample.flags.paddingValue << 1 | sample.flags.isNonSyncSample;
          bytes[bytesOffest++] = sample.flags.degradationPriority & 240 << 8;
          bytes[bytesOffest++] = sample.flags.degradationPriority & 15;
          bytes[bytesOffest++] = (sample.compositionTimeOffset & 4278190080) >>> 24;
          bytes[bytesOffest++] = (sample.compositionTimeOffset & 16711680) >>> 16;
          bytes[bytesOffest++] = (sample.compositionTimeOffset & 65280) >>> 8;
          bytes[bytesOffest++] = sample.compositionTimeOffset & 255;
        }
        return box(types.trun, bytes);
      };
      audioTrun = function audioTrun2(track, offset) {
        var bytes, bytesOffest, header, samples, sample, i;
        samples = track.samples || [];
        offset += 8 + 12 + 8 * samples.length;
        header = trunHeader(samples, offset);
        bytes = new Uint8Array(header.length + samples.length * 8);
        bytes.set(header);
        bytesOffest = header.length;
        for (i = 0; i < samples.length; i++) {
          sample = samples[i];
          bytes[bytesOffest++] = (sample.duration & 4278190080) >>> 24;
          bytes[bytesOffest++] = (sample.duration & 16711680) >>> 16;
          bytes[bytesOffest++] = (sample.duration & 65280) >>> 8;
          bytes[bytesOffest++] = sample.duration & 255;
          bytes[bytesOffest++] = (sample.size & 4278190080) >>> 24;
          bytes[bytesOffest++] = (sample.size & 16711680) >>> 16;
          bytes[bytesOffest++] = (sample.size & 65280) >>> 8;
          bytes[bytesOffest++] = sample.size & 255;
        }
        return box(types.trun, bytes);
      };
      trun = function trun2(track, offset) {
        if (track.type === "audio") {
          return audioTrun(track, offset);
        }
        return videoTrun(track, offset);
      };
    })();
    module.exports = {
      ftyp,
      mdat,
      moof,
      moov,
      initSegment: function initSegment(tracks) {
        var fileType = ftyp(), movie = moov(tracks), result;
        result = new Uint8Array(fileType.byteLength + movie.byteLength);
        result.set(fileType);
        result.set(movie, fileType.byteLength);
        return result;
      }
    };
  }
});

// node_modules/mux.js/es/utils/bin.js
var require_bin = __commonJS({
  "node_modules/mux.js/es/utils/bin.js"(exports, module) {
    var toUnsigned = function toUnsigned2(value) {
      return value >>> 0;
    };
    var toHexString = function toHexString2(value) {
      return ("00" + value.toString(16)).slice(-2);
    };
    module.exports = {
      toUnsigned,
      toHexString
    };
  }
});

// node_modules/mux.js/es/mp4/parse-type.js
var require_parse_type = __commonJS({
  "node_modules/mux.js/es/mp4/parse-type.js"(exports, module) {
    var parseType = function parseType2(buffer) {
      var result = "";
      result += String.fromCharCode(buffer[0]);
      result += String.fromCharCode(buffer[1]);
      result += String.fromCharCode(buffer[2]);
      result += String.fromCharCode(buffer[3]);
      return result;
    };
    module.exports = parseType;
  }
});

// node_modules/mux.js/es/mp4/find-box.js
var require_find_box = __commonJS({
  "node_modules/mux.js/es/mp4/find-box.js"(exports, module) {
    var toUnsigned = require_bin().toUnsigned;
    var parseType = require_parse_type();
    var findBox = function findBox2(data, path) {
      var results = [], i, size, type, end, subresults;
      if (!path.length) {
        return null;
      }
      for (i = 0; i < data.byteLength; ) {
        size = toUnsigned(data[i] << 24 | data[i + 1] << 16 | data[i + 2] << 8 | data[i + 3]);
        type = parseType(data.subarray(i + 4, i + 8));
        end = size > 1 ? i + size : data.byteLength;
        if (type === path[0]) {
          if (path.length === 1) {
            results.push(data.subarray(i + 8, end));
          } else {
            subresults = findBox2(data.subarray(i + 8, end), path.slice(1));
            if (subresults.length) {
              results = results.concat(subresults);
            }
          }
        }
        i = end;
      }
      return results;
    };
    module.exports = findBox;
  }
});

// node_modules/mux.js/es/utils/string.js
var require_string = __commonJS({
  "node_modules/mux.js/es/utils/string.js"(exports, module) {
    var uint8ToCString = function uint8ToCString2(data) {
      var index = 0;
      var curChar = String.fromCharCode(data[index]);
      var retString = "";
      while (curChar !== "\0") {
        retString += curChar;
        index++;
        curChar = String.fromCharCode(data[index]);
      }
      retString += curChar;
      return retString;
    };
    module.exports = {
      uint8ToCString
    };
  }
});

// node_modules/mux.js/es/mp4/emsg.js
var require_emsg = __commonJS({
  "node_modules/mux.js/es/mp4/emsg.js"(exports, module) {
    var uint8ToCString = require_string().uint8ToCString;
    var getUint64 = require_numbers().getUint64;
    var parseEmsgBox = function parseEmsgBox2(boxData) {
      var offset = 4;
      var version = boxData[0];
      var scheme_id_uri, value, timescale, presentation_time, presentation_time_delta, event_duration, id, message_data;
      if (version === 0) {
        scheme_id_uri = uint8ToCString(boxData.subarray(offset));
        offset += scheme_id_uri.length;
        value = uint8ToCString(boxData.subarray(offset));
        offset += value.length;
        var dv = new DataView(boxData.buffer);
        timescale = dv.getUint32(offset);
        offset += 4;
        presentation_time_delta = dv.getUint32(offset);
        offset += 4;
        event_duration = dv.getUint32(offset);
        offset += 4;
        id = dv.getUint32(offset);
        offset += 4;
      } else if (version === 1) {
        var dv = new DataView(boxData.buffer);
        timescale = dv.getUint32(offset);
        offset += 4;
        presentation_time = getUint64(boxData.subarray(offset));
        offset += 8;
        event_duration = dv.getUint32(offset);
        offset += 4;
        id = dv.getUint32(offset);
        offset += 4;
        scheme_id_uri = uint8ToCString(boxData.subarray(offset));
        offset += scheme_id_uri.length;
        value = uint8ToCString(boxData.subarray(offset));
        offset += value.length;
      }
      message_data = new Uint8Array(boxData.subarray(offset, boxData.byteLength));
      var emsgBox = {
        scheme_id_uri,
        value,
        // if timescale is undefined or 0 set to 1 
        timescale: timescale ? timescale : 1,
        presentation_time,
        presentation_time_delta,
        event_duration,
        id,
        message_data
      };
      return isValidEmsgBox(version, emsgBox) ? emsgBox : void 0;
    };
    var scaleTime = function scaleTime2(presentationTime, timescale, timeDelta, offset) {
      return presentationTime || presentationTime === 0 ? presentationTime / timescale : offset + timeDelta / timescale;
    };
    var isValidEmsgBox = function isValidEmsgBox2(version, emsg) {
      var hasScheme = emsg.scheme_id_uri !== "\0";
      var isValidV0Box = version === 0 && isDefined(emsg.presentation_time_delta) && hasScheme;
      var isValidV1Box = version === 1 && isDefined(emsg.presentation_time) && hasScheme;
      return !(version > 1) && isValidV0Box || isValidV1Box;
    };
    var isDefined = function isDefined2(data) {
      return data !== void 0 || data !== null;
    };
    module.exports = {
      parseEmsgBox,
      scaleTime
    };
  }
});

// node_modules/mux.js/es/tools/parse-tfhd.js
var require_parse_tfhd = __commonJS({
  "node_modules/mux.js/es/tools/parse-tfhd.js"(exports, module) {
    var tfhd = function tfhd2(data) {
      var view = new DataView(data.buffer, data.byteOffset, data.byteLength), result = {
        version: data[0],
        flags: new Uint8Array(data.subarray(1, 4)),
        trackId: view.getUint32(4)
      }, baseDataOffsetPresent = result.flags[2] & 1, sampleDescriptionIndexPresent = result.flags[2] & 2, defaultSampleDurationPresent = result.flags[2] & 8, defaultSampleSizePresent = result.flags[2] & 16, defaultSampleFlagsPresent = result.flags[2] & 32, durationIsEmpty = result.flags[0] & 65536, defaultBaseIsMoof = result.flags[0] & 131072, i;
      i = 8;
      if (baseDataOffsetPresent) {
        i += 4;
        result.baseDataOffset = view.getUint32(12);
        i += 4;
      }
      if (sampleDescriptionIndexPresent) {
        result.sampleDescriptionIndex = view.getUint32(i);
        i += 4;
      }
      if (defaultSampleDurationPresent) {
        result.defaultSampleDuration = view.getUint32(i);
        i += 4;
      }
      if (defaultSampleSizePresent) {
        result.defaultSampleSize = view.getUint32(i);
        i += 4;
      }
      if (defaultSampleFlagsPresent) {
        result.defaultSampleFlags = view.getUint32(i);
      }
      if (durationIsEmpty) {
        result.durationIsEmpty = true;
      }
      if (!baseDataOffsetPresent && defaultBaseIsMoof) {
        result.baseDataOffsetIsMoof = true;
      }
      return result;
    };
    module.exports = tfhd;
  }
});

// node_modules/mux.js/es/tools/parse-sample-flags.js
var require_parse_sample_flags = __commonJS({
  "node_modules/mux.js/es/tools/parse-sample-flags.js"(exports, module) {
    var parseSampleFlags = function parseSampleFlags2(flags) {
      return {
        isLeading: (flags[0] & 12) >>> 2,
        dependsOn: flags[0] & 3,
        isDependedOn: (flags[1] & 192) >>> 6,
        hasRedundancy: (flags[1] & 48) >>> 4,
        paddingValue: (flags[1] & 14) >>> 1,
        isNonSyncSample: flags[1] & 1,
        degradationPriority: flags[2] << 8 | flags[3]
      };
    };
    module.exports = parseSampleFlags;
  }
});

// node_modules/mux.js/es/tools/parse-trun.js
var require_parse_trun = __commonJS({
  "node_modules/mux.js/es/tools/parse-trun.js"(exports, module) {
    var parseSampleFlags = require_parse_sample_flags();
    var trun = function trun2(data) {
      var result = {
        version: data[0],
        flags: new Uint8Array(data.subarray(1, 4)),
        samples: []
      }, view = new DataView(data.buffer, data.byteOffset, data.byteLength), dataOffsetPresent = result.flags[2] & 1, firstSampleFlagsPresent = result.flags[2] & 4, sampleDurationPresent = result.flags[1] & 1, sampleSizePresent = result.flags[1] & 2, sampleFlagsPresent = result.flags[1] & 4, sampleCompositionTimeOffsetPresent = result.flags[1] & 8, sampleCount = view.getUint32(4), offset = 8, sample;
      if (dataOffsetPresent) {
        result.dataOffset = view.getInt32(offset);
        offset += 4;
      }
      if (firstSampleFlagsPresent && sampleCount) {
        sample = {
          flags: parseSampleFlags(data.subarray(offset, offset + 4))
        };
        offset += 4;
        if (sampleDurationPresent) {
          sample.duration = view.getUint32(offset);
          offset += 4;
        }
        if (sampleSizePresent) {
          sample.size = view.getUint32(offset);
          offset += 4;
        }
        if (sampleCompositionTimeOffsetPresent) {
          if (result.version === 1) {
            sample.compositionTimeOffset = view.getInt32(offset);
          } else {
            sample.compositionTimeOffset = view.getUint32(offset);
          }
          offset += 4;
        }
        result.samples.push(sample);
        sampleCount--;
      }
      while (sampleCount--) {
        sample = {};
        if (sampleDurationPresent) {
          sample.duration = view.getUint32(offset);
          offset += 4;
        }
        if (sampleSizePresent) {
          sample.size = view.getUint32(offset);
          offset += 4;
        }
        if (sampleFlagsPresent) {
          sample.flags = parseSampleFlags(data.subarray(offset, offset + 4));
          offset += 4;
        }
        if (sampleCompositionTimeOffsetPresent) {
          if (result.version === 1) {
            sample.compositionTimeOffset = view.getInt32(offset);
          } else {
            sample.compositionTimeOffset = view.getUint32(offset);
          }
          offset += 4;
        }
        result.samples.push(sample);
      }
      return result;
    };
    module.exports = trun;
  }
});

// node_modules/mux.js/es/tools/parse-tfdt.js
var require_parse_tfdt = __commonJS({
  "node_modules/mux.js/es/tools/parse-tfdt.js"(exports, module) {
    var toUnsigned = require_bin().toUnsigned;
    var getUint64 = require_numbers().getUint64;
    var tfdt = function tfdt2(data) {
      var result = {
        version: data[0],
        flags: new Uint8Array(data.subarray(1, 4))
      };
      if (result.version === 1) {
        result.baseMediaDecodeTime = getUint64(data.subarray(4));
      } else {
        result.baseMediaDecodeTime = toUnsigned(data[4] << 24 | data[5] << 16 | data[6] << 8 | data[7]);
      }
      return result;
    };
    module.exports = tfdt;
  }
});

// node_modules/global/window.js
var require_window = __commonJS({
  "node_modules/global/window.js"(exports, module) {
    var win;
    if (typeof window !== "undefined") {
      win = window;
    } else if (typeof global !== "undefined") {
      win = global;
    } else if (typeof self !== "undefined") {
      win = self;
    } else {
      win = {};
    }
    module.exports = win;
  }
});

// node_modules/mux.js/es/utils/typed-array.js
var require_typed_array = __commonJS({
  "node_modules/mux.js/es/utils/typed-array.js"(exports, module) {
    var typedArrayIndexOf = function typedArrayIndexOf2(typedArray, element, fromIndex) {
      if (!typedArray) {
        return -1;
      }
      var currentIndex = fromIndex;
      for (; currentIndex < typedArray.length; currentIndex++) {
        if (typedArray[currentIndex] === element) {
          return currentIndex;
        }
      }
      return -1;
    };
    module.exports = {
      typedArrayIndexOf
    };
  }
});

// node_modules/mux.js/es/tools/parse-id3.js
var require_parse_id3 = __commonJS({
  "node_modules/mux.js/es/tools/parse-id3.js"(exports, module) {
    "use strict";
    var typedArrayIndexOf = require_typed_array().typedArrayIndexOf;
    var textEncodingDescriptionByte = {
      Iso88591: 0,
      // ISO-8859-1, terminated with \0.
      Utf16: 1,
      // UTF-16 encoded Unicode BOM, terminated with \0\0
      Utf16be: 2,
      // UTF-16BE encoded Unicode, without BOM, terminated with \0\0
      Utf8: 3
      // UTF-8 encoded Unicode, terminated with \0
    };
    var percentEncode = function percentEncode2(bytes, start, end) {
      var i, result = "";
      for (i = start; i < end; i++) {
        result += "%" + ("00" + bytes[i].toString(16)).slice(-2);
      }
      return result;
    };
    var parseUtf8 = function parseUtf82(bytes, start, end) {
      return decodeURIComponent(percentEncode(bytes, start, end));
    };
    var parseIso88591 = function parseIso885912(bytes, start, end) {
      return unescape(percentEncode(bytes, start, end));
    };
    var parseSyncSafeInteger = function parseSyncSafeInteger2(data) {
      return data[0] << 21 | data[1] << 14 | data[2] << 7 | data[3];
    };
    var frameParsers = {
      "APIC": function APIC(frame) {
        var i = 1, mimeTypeEndIndex, descriptionEndIndex, LINK_MIME_TYPE = "-->";
        if (frame.data[0] !== textEncodingDescriptionByte.Utf8) {
          return;
        }
        mimeTypeEndIndex = typedArrayIndexOf(frame.data, 0, i);
        if (mimeTypeEndIndex < 0) {
          return;
        }
        frame.mimeType = parseIso88591(frame.data, i, mimeTypeEndIndex);
        i = mimeTypeEndIndex + 1;
        frame.pictureType = frame.data[i];
        i++;
        descriptionEndIndex = typedArrayIndexOf(frame.data, 0, i);
        if (descriptionEndIndex < 0) {
          return;
        }
        frame.description = parseUtf8(frame.data, i, descriptionEndIndex);
        i = descriptionEndIndex + 1;
        if (frame.mimeType === LINK_MIME_TYPE) {
          frame.url = parseIso88591(frame.data, i, frame.data.length);
        } else {
          frame.pictureData = frame.data.subarray(i, frame.data.length);
        }
      },
      "T*": function T(frame) {
        if (frame.data[0] !== textEncodingDescriptionByte.Utf8) {
          return;
        }
        frame.value = parseUtf8(frame.data, 1, frame.data.length).replace(/\0*$/, "");
        frame.values = frame.value.split("\0");
      },
      "TXXX": function TXXX(frame) {
        var descriptionEndIndex;
        if (frame.data[0] !== textEncodingDescriptionByte.Utf8) {
          return;
        }
        descriptionEndIndex = typedArrayIndexOf(frame.data, 0, 1);
        if (descriptionEndIndex === -1) {
          return;
        }
        frame.description = parseUtf8(frame.data, 1, descriptionEndIndex);
        frame.value = parseUtf8(frame.data, descriptionEndIndex + 1, frame.data.length).replace(/\0*$/, "");
        frame.data = frame.value;
      },
      "W*": function W(frame) {
        frame.url = parseIso88591(frame.data, 0, frame.data.length).replace(/\0.*$/, "");
      },
      "WXXX": function WXXX(frame) {
        var descriptionEndIndex;
        if (frame.data[0] !== textEncodingDescriptionByte.Utf8) {
          return;
        }
        descriptionEndIndex = typedArrayIndexOf(frame.data, 0, 1);
        if (descriptionEndIndex === -1) {
          return;
        }
        frame.description = parseUtf8(frame.data, 1, descriptionEndIndex);
        frame.url = parseIso88591(frame.data, descriptionEndIndex + 1, frame.data.length).replace(/\0.*$/, "");
      },
      "PRIV": function PRIV(frame) {
        var i;
        for (i = 0; i < frame.data.length; i++) {
          if (frame.data[i] === 0) {
            frame.owner = parseIso88591(frame.data, 0, i);
            break;
          }
        }
        frame.privateData = frame.data.subarray(i + 1);
        frame.data = frame.privateData;
      }
    };
    var parseId3Frames = function parseId3Frames2(data) {
      var frameSize, frameHeader, frameStart = 10, tagSize = 0, frames = [];
      if (data.length < 10 || data[0] !== "I".charCodeAt(0) || data[1] !== "D".charCodeAt(0) || data[2] !== "3".charCodeAt(0)) {
        return;
      }
      tagSize = parseSyncSafeInteger(data.subarray(6, 10));
      tagSize += 10;
      var hasExtendedHeader = data[5] & 64;
      if (hasExtendedHeader) {
        frameStart += 4;
        frameStart += parseSyncSafeInteger(data.subarray(10, 14));
        tagSize -= parseSyncSafeInteger(data.subarray(16, 20));
      }
      do {
        frameSize = parseSyncSafeInteger(data.subarray(frameStart + 4, frameStart + 8));
        if (frameSize < 1) {
          break;
        }
        frameHeader = String.fromCharCode(data[frameStart], data[frameStart + 1], data[frameStart + 2], data[frameStart + 3]);
        var frame = {
          id: frameHeader,
          data: data.subarray(frameStart + 10, frameStart + frameSize + 10)
        };
        frame.key = frame.id;
        if (frameParsers[frame.id]) {
          frameParsers[frame.id](frame);
        } else if (frame.id[0] === "T") {
          frameParsers["T*"](frame);
        } else if (frame.id[0] === "W") {
          frameParsers["W*"](frame);
        }
        frames.push(frame);
        frameStart += 10;
        frameStart += frameSize;
      } while (frameStart < tagSize);
      return frames;
    };
    module.exports = {
      parseId3Frames,
      parseSyncSafeInteger,
      frameParsers
    };
  }
});

// node_modules/mux.js/es/mp4/probe.js
var require_probe = __commonJS({
  "node_modules/mux.js/es/mp4/probe.js"(exports, module) {
    "use strict";
    var toUnsigned = require_bin().toUnsigned;
    var toHexString = require_bin().toHexString;
    var findBox = require_find_box();
    var parseType = require_parse_type();
    var emsg = require_emsg();
    var parseTfhd2 = require_parse_tfhd();
    var parseTrun2 = require_parse_trun();
    var parseTfdt2 = require_parse_tfdt();
    var getUint64 = require_numbers().getUint64;
    var timescale;
    var startTime;
    var compositionStartTime;
    var getVideoTrackIds;
    var getTracks;
    var getTimescaleFromMediaHeader;
    var getEmsgID3;
    var window2 = require_window();
    var parseId3Frames = require_parse_id3().parseId3Frames;
    timescale = function timescale2(init) {
      var result = {}, traks = findBox(init, ["moov", "trak"]);
      return traks.reduce(function(result2, trak) {
        var tkhd, version, index, id, mdhd;
        tkhd = findBox(trak, ["tkhd"])[0];
        if (!tkhd) {
          return null;
        }
        version = tkhd[0];
        index = version === 0 ? 12 : 20;
        id = toUnsigned(tkhd[index] << 24 | tkhd[index + 1] << 16 | tkhd[index + 2] << 8 | tkhd[index + 3]);
        mdhd = findBox(trak, ["mdia", "mdhd"])[0];
        if (!mdhd) {
          return null;
        }
        version = mdhd[0];
        index = version === 0 ? 12 : 20;
        result2[id] = toUnsigned(mdhd[index] << 24 | mdhd[index + 1] << 16 | mdhd[index + 2] << 8 | mdhd[index + 3]);
        return result2;
      }, result);
    };
    startTime = function startTime2(timescale2, fragment) {
      var trafs, result;
      trafs = findBox(fragment, ["moof", "traf"]);
      var lowestTime = trafs.reduce(function(acc, traf) {
        var tfhd = findBox(traf, ["tfhd"])[0];
        var id = toUnsigned(tfhd[4] << 24 | tfhd[5] << 16 | tfhd[6] << 8 | tfhd[7]);
        var scale = timescale2[id] || 9e4;
        var tfdt = findBox(traf, ["tfdt"])[0];
        var dv = new DataView(tfdt.buffer, tfdt.byteOffset, tfdt.byteLength);
        var baseTime;
        if (tfdt[0] === 1) {
          baseTime = getUint64(tfdt.subarray(4, 12));
        } else {
          baseTime = dv.getUint32(4);
        }
        var seconds;
        if (typeof baseTime === "bigint") {
          seconds = baseTime / window2.BigInt(scale);
        } else if (typeof baseTime === "number" && !isNaN(baseTime)) {
          seconds = baseTime / scale;
        }
        if (seconds < Number.MAX_SAFE_INTEGER) {
          seconds = Number(seconds);
        }
        if (seconds < acc) {
          acc = seconds;
        }
        return acc;
      }, Infinity);
      return typeof lowestTime === "bigint" || isFinite(lowestTime) ? lowestTime : 0;
    };
    compositionStartTime = function compositionStartTime2(timescales, fragment) {
      var trafBoxes = findBox(fragment, ["moof", "traf"]);
      var baseMediaDecodeTime = 0;
      var compositionTimeOffset = 0;
      var trackId;
      if (trafBoxes && trafBoxes.length) {
        var tfhd = findBox(trafBoxes[0], ["tfhd"])[0];
        var trun = findBox(trafBoxes[0], ["trun"])[0];
        var tfdt = findBox(trafBoxes[0], ["tfdt"])[0];
        if (tfhd) {
          var parsedTfhd = parseTfhd2(tfhd);
          trackId = parsedTfhd.trackId;
        }
        if (tfdt) {
          var parsedTfdt = parseTfdt2(tfdt);
          baseMediaDecodeTime = parsedTfdt.baseMediaDecodeTime;
        }
        if (trun) {
          var parsedTrun = parseTrun2(trun);
          if (parsedTrun.samples && parsedTrun.samples.length) {
            compositionTimeOffset = parsedTrun.samples[0].compositionTimeOffset || 0;
          }
        }
      }
      var timescale2 = timescales[trackId] || 9e4;
      if (typeof baseMediaDecodeTime === "bigint") {
        compositionTimeOffset = window2.BigInt(compositionTimeOffset);
        timescale2 = window2.BigInt(timescale2);
      }
      var result = (baseMediaDecodeTime + compositionTimeOffset) / timescale2;
      if (typeof result === "bigint" && result < Number.MAX_SAFE_INTEGER) {
        result = Number(result);
      }
      return result;
    };
    getVideoTrackIds = function getVideoTrackIds2(init) {
      var traks = findBox(init, ["moov", "trak"]);
      var videoTrackIds = [];
      traks.forEach(function(trak) {
        var hdlrs = findBox(trak, ["mdia", "hdlr"]);
        var tkhds = findBox(trak, ["tkhd"]);
        hdlrs.forEach(function(hdlr, index) {
          var handlerType = parseType(hdlr.subarray(8, 12));
          var tkhd = tkhds[index];
          var view;
          var version;
          var trackId;
          if (handlerType === "vide") {
            view = new DataView(tkhd.buffer, tkhd.byteOffset, tkhd.byteLength);
            version = view.getUint8(0);
            trackId = version === 0 ? view.getUint32(12) : view.getUint32(20);
            videoTrackIds.push(trackId);
          }
        });
      });
      return videoTrackIds;
    };
    getTimescaleFromMediaHeader = function getTimescaleFromMediaHeader2(mdhd) {
      var version = mdhd[0];
      var index = version === 0 ? 12 : 20;
      return toUnsigned(mdhd[index] << 24 | mdhd[index + 1] << 16 | mdhd[index + 2] << 8 | mdhd[index + 3]);
    };
    getTracks = function getTracks2(init) {
      var traks = findBox(init, ["moov", "trak"]);
      var tracks = [];
      traks.forEach(function(trak) {
        var track = {};
        var tkhd = findBox(trak, ["tkhd"])[0];
        var view, tkhdVersion;
        if (tkhd) {
          view = new DataView(tkhd.buffer, tkhd.byteOffset, tkhd.byteLength);
          tkhdVersion = view.getUint8(0);
          track.id = tkhdVersion === 0 ? view.getUint32(12) : view.getUint32(20);
        }
        var hdlr = findBox(trak, ["mdia", "hdlr"])[0];
        if (hdlr) {
          var type = parseType(hdlr.subarray(8, 12));
          if (type === "vide") {
            track.type = "video";
          } else if (type === "soun") {
            track.type = "audio";
          } else {
            track.type = type;
          }
        }
        var stsd = findBox(trak, ["mdia", "minf", "stbl", "stsd"])[0];
        if (stsd) {
          var sampleDescriptions = stsd.subarray(8);
          track.codec = parseType(sampleDescriptions.subarray(4, 8));
          var codecBox = findBox(sampleDescriptions, [track.codec])[0];
          var codecConfig, codecConfigType;
          if (codecBox) {
            if (/^[asm]vc[1-9]$/i.test(track.codec)) {
              codecConfig = codecBox.subarray(78);
              codecConfigType = parseType(codecConfig.subarray(4, 8));
              if (codecConfigType === "avcC" && codecConfig.length > 11) {
                track.codec += ".";
                track.codec += toHexString(codecConfig[9]);
                track.codec += toHexString(codecConfig[10]);
                track.codec += toHexString(codecConfig[11]);
              } else {
                track.codec = "avc1.4d400d";
              }
            } else if (/^mp4[a,v]$/i.test(track.codec)) {
              codecConfig = codecBox.subarray(28);
              codecConfigType = parseType(codecConfig.subarray(4, 8));
              if (codecConfigType === "esds" && codecConfig.length > 20 && codecConfig[19] !== 0) {
                track.codec += "." + toHexString(codecConfig[19]);
                track.codec += "." + toHexString(codecConfig[20] >>> 2 & 63).replace(/^0/, "");
              } else {
                track.codec = "mp4a.40.2";
              }
            } else {
              track.codec = track.codec.toLowerCase();
            }
          }
        }
        var mdhd = findBox(trak, ["mdia", "mdhd"])[0];
        if (mdhd) {
          track.timescale = getTimescaleFromMediaHeader(mdhd);
        }
        tracks.push(track);
      });
      return tracks;
    };
    getEmsgID3 = function getEmsgID32(segmentData, offset) {
      if (offset === void 0) {
        offset = 0;
      }
      var emsgBoxes = findBox(segmentData, ["emsg"]);
      return emsgBoxes.map(function(data) {
        var parsedBox = emsg.parseEmsgBox(new Uint8Array(data));
        var parsedId3Frames = parseId3Frames(parsedBox.message_data);
        return {
          cueTime: emsg.scaleTime(parsedBox.presentation_time, parsedBox.timescale, parsedBox.presentation_time_delta, offset),
          duration: emsg.scaleTime(parsedBox.event_duration, parsedBox.timescale),
          frames: parsedId3Frames
        };
      });
    };
    module.exports = {
      // export mp4 inspector's findBox and parseType for backwards compatibility
      findBox,
      parseType,
      timescale,
      startTime,
      compositionStartTime,
      videoTrackIds: getVideoTrackIds,
      tracks: getTracks,
      getTimescaleFromMediaHeader,
      getEmsgID3
    };
  }
});

// node_modules/mux.js/es/mp4/frame-utils.js
var require_frame_utils = __commonJS({
  "node_modules/mux.js/es/mp4/frame-utils.js"(exports, module) {
    var groupNalsIntoFrames = function groupNalsIntoFrames2(nalUnits) {
      var i, currentNal, currentFrame = [], frames = [];
      frames.byteLength = 0;
      frames.nalCount = 0;
      frames.duration = 0;
      currentFrame.byteLength = 0;
      for (i = 0; i < nalUnits.length; i++) {
        currentNal = nalUnits[i];
        if (currentNal.nalUnitType === "access_unit_delimiter_rbsp") {
          if (currentFrame.length) {
            currentFrame.duration = currentNal.dts - currentFrame.dts;
            frames.byteLength += currentFrame.byteLength;
            frames.nalCount += currentFrame.length;
            frames.duration += currentFrame.duration;
            frames.push(currentFrame);
          }
          currentFrame = [currentNal];
          currentFrame.byteLength = currentNal.data.byteLength;
          currentFrame.pts = currentNal.pts;
          currentFrame.dts = currentNal.dts;
        } else {
          if (currentNal.nalUnitType === "slice_layer_without_partitioning_rbsp_idr") {
            currentFrame.keyFrame = true;
          }
          currentFrame.duration = currentNal.dts - currentFrame.dts;
          currentFrame.byteLength += currentNal.data.byteLength;
          currentFrame.push(currentNal);
        }
      }
      if (frames.length && (!currentFrame.duration || currentFrame.duration <= 0)) {
        currentFrame.duration = frames[frames.length - 1].duration;
      }
      frames.byteLength += currentFrame.byteLength;
      frames.nalCount += currentFrame.length;
      frames.duration += currentFrame.duration;
      frames.push(currentFrame);
      return frames;
    };
    var groupFramesIntoGops = function groupFramesIntoGops2(frames) {
      var i, currentFrame, currentGop = [], gops = [];
      currentGop.byteLength = 0;
      currentGop.nalCount = 0;
      currentGop.duration = 0;
      currentGop.pts = frames[0].pts;
      currentGop.dts = frames[0].dts;
      gops.byteLength = 0;
      gops.nalCount = 0;
      gops.duration = 0;
      gops.pts = frames[0].pts;
      gops.dts = frames[0].dts;
      for (i = 0; i < frames.length; i++) {
        currentFrame = frames[i];
        if (currentFrame.keyFrame) {
          if (currentGop.length) {
            gops.push(currentGop);
            gops.byteLength += currentGop.byteLength;
            gops.nalCount += currentGop.nalCount;
            gops.duration += currentGop.duration;
          }
          currentGop = [currentFrame];
          currentGop.nalCount = currentFrame.length;
          currentGop.byteLength = currentFrame.byteLength;
          currentGop.pts = currentFrame.pts;
          currentGop.dts = currentFrame.dts;
          currentGop.duration = currentFrame.duration;
        } else {
          currentGop.duration += currentFrame.duration;
          currentGop.nalCount += currentFrame.length;
          currentGop.byteLength += currentFrame.byteLength;
          currentGop.push(currentFrame);
        }
      }
      if (gops.length && currentGop.duration <= 0) {
        currentGop.duration = gops[gops.length - 1].duration;
      }
      gops.byteLength += currentGop.byteLength;
      gops.nalCount += currentGop.nalCount;
      gops.duration += currentGop.duration;
      gops.push(currentGop);
      return gops;
    };
    var extendFirstKeyFrame = function extendFirstKeyFrame2(gops) {
      var currentGop;
      if (!gops[0][0].keyFrame && gops.length > 1) {
        currentGop = gops.shift();
        gops.byteLength -= currentGop.byteLength;
        gops.nalCount -= currentGop.nalCount;
        gops[0][0].dts = currentGop.dts;
        gops[0][0].pts = currentGop.pts;
        gops[0][0].duration += currentGop.duration;
      }
      return gops;
    };
    var createDefaultSample = function createDefaultSample2() {
      return {
        size: 0,
        flags: {
          isLeading: 0,
          dependsOn: 1,
          isDependedOn: 0,
          hasRedundancy: 0,
          degradationPriority: 0,
          isNonSyncSample: 1
        }
      };
    };
    var sampleForFrame = function sampleForFrame2(frame, dataOffset) {
      var sample = createDefaultSample();
      sample.dataOffset = dataOffset;
      sample.compositionTimeOffset = frame.pts - frame.dts;
      sample.duration = frame.duration;
      sample.size = 4 * frame.length;
      sample.size += frame.byteLength;
      if (frame.keyFrame) {
        sample.flags.dependsOn = 2;
        sample.flags.isNonSyncSample = 0;
      }
      return sample;
    };
    var generateSampleTable = function generateSampleTable2(gops, baseDataOffset) {
      var h, i, sample, currentGop, currentFrame, dataOffset = baseDataOffset || 0, samples = [];
      for (h = 0; h < gops.length; h++) {
        currentGop = gops[h];
        for (i = 0; i < currentGop.length; i++) {
          currentFrame = currentGop[i];
          sample = sampleForFrame(currentFrame, dataOffset);
          dataOffset += sample.size;
          samples.push(sample);
        }
      }
      return samples;
    };
    var concatenateNalData = function concatenateNalData2(gops) {
      var h, i, j, currentGop, currentFrame, currentNal, dataOffset = 0, nalsByteLength = gops.byteLength, numberOfNals = gops.nalCount, totalByteLength = nalsByteLength + 4 * numberOfNals, data = new Uint8Array(totalByteLength), view = new DataView(data.buffer);
      for (h = 0; h < gops.length; h++) {
        currentGop = gops[h];
        for (i = 0; i < currentGop.length; i++) {
          currentFrame = currentGop[i];
          for (j = 0; j < currentFrame.length; j++) {
            currentNal = currentFrame[j];
            view.setUint32(dataOffset, currentNal.data.byteLength);
            dataOffset += 4;
            data.set(currentNal.data, dataOffset);
            dataOffset += currentNal.data.byteLength;
          }
        }
      }
      return data;
    };
    var generateSampleTableForFrame = function generateSampleTableForFrame2(frame, baseDataOffset) {
      var sample, dataOffset = baseDataOffset || 0, samples = [];
      sample = sampleForFrame(frame, dataOffset);
      samples.push(sample);
      return samples;
    };
    var concatenateNalDataForFrame = function concatenateNalDataForFrame2(frame) {
      var i, currentNal, dataOffset = 0, nalsByteLength = frame.byteLength, numberOfNals = frame.length, totalByteLength = nalsByteLength + 4 * numberOfNals, data = new Uint8Array(totalByteLength), view = new DataView(data.buffer);
      for (i = 0; i < frame.length; i++) {
        currentNal = frame[i];
        view.setUint32(dataOffset, currentNal.data.byteLength);
        dataOffset += 4;
        data.set(currentNal.data, dataOffset);
        dataOffset += currentNal.data.byteLength;
      }
      return data;
    };
    module.exports = {
      groupNalsIntoFrames,
      groupFramesIntoGops,
      extendFirstKeyFrame,
      generateSampleTable,
      concatenateNalData,
      generateSampleTableForFrame,
      concatenateNalDataForFrame
    };
  }
});

// node_modules/mux.js/es/data/silence.js
var require_silence = __commonJS({
  "node_modules/mux.js/es/data/silence.js"(exports, module) {
    var highPrefix = [33, 16, 5, 32, 164, 27];
    var lowPrefix = [33, 65, 108, 84, 1, 2, 4, 8, 168, 2, 4, 8, 17, 191, 252];
    var zeroFill = function zeroFill2(count) {
      var a = [];
      while (count--) {
        a.push(0);
      }
      return a;
    };
    var makeTable = function makeTable2(metaTable) {
      return Object.keys(metaTable).reduce(function(obj, key) {
        obj[key] = new Uint8Array(metaTable[key].reduce(function(arr, part) {
          return arr.concat(part);
        }, []));
        return obj;
      }, {});
    };
    var silence;
    module.exports = function() {
      if (!silence) {
        var coneOfSilence = {
          96e3: [highPrefix, [227, 64], zeroFill(154), [56]],
          88200: [highPrefix, [231], zeroFill(170), [56]],
          64e3: [highPrefix, [248, 192], zeroFill(240), [56]],
          48e3: [highPrefix, [255, 192], zeroFill(268), [55, 148, 128], zeroFill(54), [112]],
          44100: [highPrefix, [255, 192], zeroFill(268), [55, 163, 128], zeroFill(84), [112]],
          32e3: [highPrefix, [255, 192], zeroFill(268), [55, 234], zeroFill(226), [112]],
          24e3: [highPrefix, [255, 192], zeroFill(268), [55, 255, 128], zeroFill(268), [111, 112], zeroFill(126), [224]],
          16e3: [highPrefix, [255, 192], zeroFill(268), [55, 255, 128], zeroFill(268), [111, 255], zeroFill(269), [223, 108], zeroFill(195), [1, 192]],
          12e3: [lowPrefix, zeroFill(268), [3, 127, 248], zeroFill(268), [6, 255, 240], zeroFill(268), [13, 255, 224], zeroFill(268), [27, 253, 128], zeroFill(259), [56]],
          11025: [lowPrefix, zeroFill(268), [3, 127, 248], zeroFill(268), [6, 255, 240], zeroFill(268), [13, 255, 224], zeroFill(268), [27, 255, 192], zeroFill(268), [55, 175, 128], zeroFill(108), [112]],
          8e3: [lowPrefix, zeroFill(268), [3, 121, 16], zeroFill(47), [7]]
        };
        silence = makeTable(coneOfSilence);
      }
      return silence;
    };
  }
});

// node_modules/mux.js/es/mp4/audio-frame-utils.js
var require_audio_frame_utils = __commonJS({
  "node_modules/mux.js/es/mp4/audio-frame-utils.js"(exports, module) {
    var coneOfSilence = require_silence();
    var clock = require_clock();
    var sumFrameByteLengths = function sumFrameByteLengths2(array) {
      var i, currentObj, sum = 0;
      for (i = 0; i < array.length; i++) {
        currentObj = array[i];
        sum += currentObj.data.byteLength;
      }
      return sum;
    };
    var prefixWithSilence = function prefixWithSilence2(track, frames, audioAppendStartTs, videoBaseMediaDecodeTime) {
      var baseMediaDecodeTimeTs, frameDuration = 0, audioGapDuration = 0, audioFillFrameCount = 0, audioFillDuration = 0, silentFrame, i, firstFrame;
      if (!frames.length) {
        return;
      }
      baseMediaDecodeTimeTs = clock.audioTsToVideoTs(track.baseMediaDecodeTime, track.samplerate);
      frameDuration = Math.ceil(clock.ONE_SECOND_IN_TS / (track.samplerate / 1024));
      if (audioAppendStartTs && videoBaseMediaDecodeTime) {
        audioGapDuration = baseMediaDecodeTimeTs - Math.max(audioAppendStartTs, videoBaseMediaDecodeTime);
        audioFillFrameCount = Math.floor(audioGapDuration / frameDuration);
        audioFillDuration = audioFillFrameCount * frameDuration;
      }
      if (audioFillFrameCount < 1 || audioFillDuration > clock.ONE_SECOND_IN_TS / 2) {
        return;
      }
      silentFrame = coneOfSilence()[track.samplerate];
      if (!silentFrame) {
        silentFrame = frames[0].data;
      }
      for (i = 0; i < audioFillFrameCount; i++) {
        firstFrame = frames[0];
        frames.splice(0, 0, {
          data: silentFrame,
          dts: firstFrame.dts - frameDuration,
          pts: firstFrame.pts - frameDuration
        });
      }
      track.baseMediaDecodeTime -= Math.floor(clock.videoTsToAudioTs(audioFillDuration, track.samplerate));
      return audioFillDuration;
    };
    var trimAdtsFramesByEarliestDts = function trimAdtsFramesByEarliestDts2(adtsFrames, track, earliestAllowedDts) {
      if (track.minSegmentDts >= earliestAllowedDts) {
        return adtsFrames;
      }
      track.minSegmentDts = Infinity;
      return adtsFrames.filter(function(currentFrame) {
        if (currentFrame.dts >= earliestAllowedDts) {
          track.minSegmentDts = Math.min(track.minSegmentDts, currentFrame.dts);
          track.minSegmentPts = track.minSegmentDts;
          return true;
        }
        return false;
      });
    };
    var generateSampleTable = function generateSampleTable2(frames) {
      var i, currentFrame, samples = [];
      for (i = 0; i < frames.length; i++) {
        currentFrame = frames[i];
        samples.push({
          size: currentFrame.data.byteLength,
          duration: 1024
          // For AAC audio, all samples contain 1024 samples
        });
      }
      return samples;
    };
    var concatenateFrameData = function concatenateFrameData2(frames) {
      var i, currentFrame, dataOffset = 0, data = new Uint8Array(sumFrameByteLengths(frames));
      for (i = 0; i < frames.length; i++) {
        currentFrame = frames[i];
        data.set(currentFrame.data, dataOffset);
        dataOffset += currentFrame.data.byteLength;
      }
      return data;
    };
    module.exports = {
      prefixWithSilence,
      trimAdtsFramesByEarliestDts,
      generateSampleTable,
      concatenateFrameData
    };
  }
});

// node_modules/mux.js/es/mp4/track-decode-info.js
var require_track_decode_info = __commonJS({
  "node_modules/mux.js/es/mp4/track-decode-info.js"(exports, module) {
    var ONE_SECOND_IN_TS = require_clock().ONE_SECOND_IN_TS;
    var collectDtsInfo = function collectDtsInfo2(track, data) {
      if (typeof data.pts === "number") {
        if (track.timelineStartInfo.pts === void 0) {
          track.timelineStartInfo.pts = data.pts;
        }
        if (track.minSegmentPts === void 0) {
          track.minSegmentPts = data.pts;
        } else {
          track.minSegmentPts = Math.min(track.minSegmentPts, data.pts);
        }
        if (track.maxSegmentPts === void 0) {
          track.maxSegmentPts = data.pts;
        } else {
          track.maxSegmentPts = Math.max(track.maxSegmentPts, data.pts);
        }
      }
      if (typeof data.dts === "number") {
        if (track.timelineStartInfo.dts === void 0) {
          track.timelineStartInfo.dts = data.dts;
        }
        if (track.minSegmentDts === void 0) {
          track.minSegmentDts = data.dts;
        } else {
          track.minSegmentDts = Math.min(track.minSegmentDts, data.dts);
        }
        if (track.maxSegmentDts === void 0) {
          track.maxSegmentDts = data.dts;
        } else {
          track.maxSegmentDts = Math.max(track.maxSegmentDts, data.dts);
        }
      }
    };
    var clearDtsInfo = function clearDtsInfo2(track) {
      delete track.minSegmentDts;
      delete track.maxSegmentDts;
      delete track.minSegmentPts;
      delete track.maxSegmentPts;
    };
    var calculateTrackBaseMediaDecodeTime = function calculateTrackBaseMediaDecodeTime2(track, keepOriginalTimestamps) {
      var baseMediaDecodeTime, scale, minSegmentDts = track.minSegmentDts;
      if (!keepOriginalTimestamps) {
        minSegmentDts -= track.timelineStartInfo.dts;
      }
      baseMediaDecodeTime = track.timelineStartInfo.baseMediaDecodeTime;
      baseMediaDecodeTime += minSegmentDts;
      baseMediaDecodeTime = Math.max(0, baseMediaDecodeTime);
      if (track.type === "audio") {
        scale = track.samplerate / ONE_SECOND_IN_TS;
        baseMediaDecodeTime *= scale;
        baseMediaDecodeTime = Math.floor(baseMediaDecodeTime);
      }
      return baseMediaDecodeTime;
    };
    module.exports = {
      clearDtsInfo,
      calculateTrackBaseMediaDecodeTime,
      collectDtsInfo
    };
  }
});

// node_modules/mux.js/es/tools/caption-packet-parser.js
var require_caption_packet_parser = __commonJS({
  "node_modules/mux.js/es/tools/caption-packet-parser.js"(exports, module) {
    "use strict";
    var USER_DATA_REGISTERED_ITU_T_T35 = 4;
    var RBSP_TRAILING_BITS = 128;
    var parseSei = function parseSei2(bytes) {
      var i = 0, result = {
        payloadType: -1,
        payloadSize: 0
      }, payloadType = 0, payloadSize = 0;
      while (i < bytes.byteLength) {
        if (bytes[i] === RBSP_TRAILING_BITS) {
          break;
        }
        while (bytes[i] === 255) {
          payloadType += 255;
          i++;
        }
        payloadType += bytes[i++];
        while (bytes[i] === 255) {
          payloadSize += 255;
          i++;
        }
        payloadSize += bytes[i++];
        if (!result.payload && payloadType === USER_DATA_REGISTERED_ITU_T_T35) {
          var userIdentifier = String.fromCharCode(bytes[i + 3], bytes[i + 4], bytes[i + 5], bytes[i + 6]);
          if (userIdentifier === "GA94") {
            result.payloadType = payloadType;
            result.payloadSize = payloadSize;
            result.payload = bytes.subarray(i, i + payloadSize);
            break;
          } else {
            result.payload = void 0;
          }
        }
        i += payloadSize;
        payloadType = 0;
        payloadSize = 0;
      }
      return result;
    };
    var parseUserData = function parseUserData2(sei) {
      if (sei.payload[0] !== 181) {
        return null;
      }
      if ((sei.payload[1] << 8 | sei.payload[2]) !== 49) {
        return null;
      }
      if (String.fromCharCode(sei.payload[3], sei.payload[4], sei.payload[5], sei.payload[6]) !== "GA94") {
        return null;
      }
      if (sei.payload[7] !== 3) {
        return null;
      }
      return sei.payload.subarray(8, sei.payload.length - 1);
    };
    var parseCaptionPackets = function parseCaptionPackets2(pts, userData) {
      var results = [], i, count, offset, data;
      if (!(userData[0] & 64)) {
        return results;
      }
      count = userData[0] & 31;
      for (i = 0; i < count; i++) {
        offset = i * 3;
        data = {
          type: userData[offset + 2] & 3,
          pts
        };
        if (userData[offset + 2] & 4) {
          data.ccData = userData[offset + 3] << 8 | userData[offset + 4];
          results.push(data);
        }
      }
      return results;
    };
    var discardEmulationPreventionBytes = function discardEmulationPreventionBytes2(data) {
      var length = data.byteLength, emulationPreventionBytesPositions = [], i = 1, newLength, newData;
      while (i < length - 2) {
        if (data[i] === 0 && data[i + 1] === 0 && data[i + 2] === 3) {
          emulationPreventionBytesPositions.push(i + 2);
          i += 2;
        } else {
          i++;
        }
      }
      if (emulationPreventionBytesPositions.length === 0) {
        return data;
      }
      newLength = length - emulationPreventionBytesPositions.length;
      newData = new Uint8Array(newLength);
      var sourceIndex = 0;
      for (i = 0; i < newLength; sourceIndex++, i++) {
        if (sourceIndex === emulationPreventionBytesPositions[0]) {
          sourceIndex++;
          emulationPreventionBytesPositions.shift();
        }
        newData[i] = data[sourceIndex];
      }
      return newData;
    };
    module.exports = {
      parseSei,
      parseUserData,
      parseCaptionPackets,
      discardEmulationPreventionBytes,
      USER_DATA_REGISTERED_ITU_T_T35
    };
  }
});

// node_modules/mux.js/es/m2ts/caption-stream.js
var require_caption_stream = __commonJS({
  "node_modules/mux.js/es/m2ts/caption-stream.js"(exports, module) {
    "use strict";
    var Stream = require_stream();
    var cea708Parser = require_caption_packet_parser();
    var CaptionStream = function CaptionStream2(options) {
      options = options || {};
      CaptionStream2.prototype.init.call(this);
      this.parse708captions_ = typeof options.parse708captions === "boolean" ? options.parse708captions : true;
      this.captionPackets_ = [];
      this.ccStreams_ = [
        new Cea608Stream(0, 0),
        // eslint-disable-line no-use-before-define
        new Cea608Stream(0, 1),
        // eslint-disable-line no-use-before-define
        new Cea608Stream(1, 0),
        // eslint-disable-line no-use-before-define
        new Cea608Stream(1, 1)
        // eslint-disable-line no-use-before-define
      ];
      if (this.parse708captions_) {
        this.cc708Stream_ = new Cea708Stream({
          captionServices: options.captionServices
        });
      }
      this.reset();
      this.ccStreams_.forEach(function(cc) {
        cc.on("data", this.trigger.bind(this, "data"));
        cc.on("partialdone", this.trigger.bind(this, "partialdone"));
        cc.on("done", this.trigger.bind(this, "done"));
      }, this);
      if (this.parse708captions_) {
        this.cc708Stream_.on("data", this.trigger.bind(this, "data"));
        this.cc708Stream_.on("partialdone", this.trigger.bind(this, "partialdone"));
        this.cc708Stream_.on("done", this.trigger.bind(this, "done"));
      }
    };
    CaptionStream.prototype = new Stream();
    CaptionStream.prototype.push = function(event) {
      var sei, userData, newCaptionPackets;
      if (event.nalUnitType !== "sei_rbsp") {
        return;
      }
      sei = cea708Parser.parseSei(event.escapedRBSP);
      if (!sei.payload) {
        return;
      }
      if (sei.payloadType !== cea708Parser.USER_DATA_REGISTERED_ITU_T_T35) {
        return;
      }
      userData = cea708Parser.parseUserData(sei);
      if (!userData) {
        return;
      }
      if (event.dts < this.latestDts_) {
        this.ignoreNextEqualDts_ = true;
        return;
      } else if (event.dts === this.latestDts_ && this.ignoreNextEqualDts_) {
        this.numSameDts_--;
        if (!this.numSameDts_) {
          this.ignoreNextEqualDts_ = false;
        }
        return;
      }
      newCaptionPackets = cea708Parser.parseCaptionPackets(event.pts, userData);
      this.captionPackets_ = this.captionPackets_.concat(newCaptionPackets);
      if (this.latestDts_ !== event.dts) {
        this.numSameDts_ = 0;
      }
      this.numSameDts_++;
      this.latestDts_ = event.dts;
    };
    CaptionStream.prototype.flushCCStreams = function(flushType) {
      this.ccStreams_.forEach(function(cc) {
        return flushType === "flush" ? cc.flush() : cc.partialFlush();
      }, this);
    };
    CaptionStream.prototype.flushStream = function(flushType) {
      if (!this.captionPackets_.length) {
        this.flushCCStreams(flushType);
        return;
      }
      this.captionPackets_.forEach(function(elem, idx) {
        elem.presortIndex = idx;
      });
      this.captionPackets_.sort(function(a, b) {
        if (a.pts === b.pts) {
          return a.presortIndex - b.presortIndex;
        }
        return a.pts - b.pts;
      });
      this.captionPackets_.forEach(function(packet) {
        if (packet.type < 2) {
          this.dispatchCea608Packet(packet);
        } else {
          this.dispatchCea708Packet(packet);
        }
      }, this);
      this.captionPackets_.length = 0;
      this.flushCCStreams(flushType);
    };
    CaptionStream.prototype.flush = function() {
      return this.flushStream("flush");
    };
    CaptionStream.prototype.partialFlush = function() {
      return this.flushStream("partialFlush");
    };
    CaptionStream.prototype.reset = function() {
      this.latestDts_ = null;
      this.ignoreNextEqualDts_ = false;
      this.numSameDts_ = 0;
      this.activeCea608Channel_ = [null, null];
      this.ccStreams_.forEach(function(ccStream) {
        ccStream.reset();
      });
    };
    CaptionStream.prototype.dispatchCea608Packet = function(packet) {
      if (this.setsTextOrXDSActive(packet)) {
        this.activeCea608Channel_[packet.type] = null;
      } else if (this.setsChannel1Active(packet)) {
        this.activeCea608Channel_[packet.type] = 0;
      } else if (this.setsChannel2Active(packet)) {
        this.activeCea608Channel_[packet.type] = 1;
      }
      if (this.activeCea608Channel_[packet.type] === null) {
        return;
      }
      this.ccStreams_[(packet.type << 1) + this.activeCea608Channel_[packet.type]].push(packet);
    };
    CaptionStream.prototype.setsChannel1Active = function(packet) {
      return (packet.ccData & 30720) === 4096;
    };
    CaptionStream.prototype.setsChannel2Active = function(packet) {
      return (packet.ccData & 30720) === 6144;
    };
    CaptionStream.prototype.setsTextOrXDSActive = function(packet) {
      return (packet.ccData & 28928) === 256 || (packet.ccData & 30974) === 4138 || (packet.ccData & 30974) === 6186;
    };
    CaptionStream.prototype.dispatchCea708Packet = function(packet) {
      if (this.parse708captions_) {
        this.cc708Stream_.push(packet);
      }
    };
    var CHARACTER_TRANSLATION_708 = {
      127: 9834,
      // ♪
      4128: 32,
      // Transparent Space
      4129: 160,
      // Nob-breaking Transparent Space
      4133: 8230,
      // …
      4138: 352,
      // Š
      4140: 338,
      // Œ
      4144: 9608,
      // █
      4145: 8216,
      // ‘
      4146: 8217,
      // ’
      4147: 8220,
      // “
      4148: 8221,
      // ”
      4149: 8226,
      // •
      4153: 8482,
      // ™
      4154: 353,
      // š
      4156: 339,
      // œ
      4157: 8480,
      // ℠
      4159: 376,
      // Ÿ
      4214: 8539,
      // ⅛
      4215: 8540,
      // ⅜
      4216: 8541,
      // ⅝
      4217: 8542,
      // ⅞
      4218: 9168,
      // ⏐
      4219: 9124,
      // ⎤
      4220: 9123,
      // ⎣
      4221: 9135,
      // ⎯
      4222: 9126,
      // ⎦
      4223: 9121,
      // ⎡
      4256: 12600
      // ㄸ (CC char)
    };
    var get708CharFromCode = function get708CharFromCode2(code) {
      var newCode = CHARACTER_TRANSLATION_708[code] || code;
      if (code & 4096 && code === newCode) {
        return "";
      }
      return String.fromCharCode(newCode);
    };
    var within708TextBlock = function within708TextBlock2(b) {
      return 32 <= b && b <= 127 || 160 <= b && b <= 255;
    };
    var Cea708Window = function Cea708Window2(windowNum) {
      this.windowNum = windowNum;
      this.reset();
    };
    Cea708Window.prototype.reset = function() {
      this.clearText();
      this.pendingNewLine = false;
      this.winAttr = {};
      this.penAttr = {};
      this.penLoc = {};
      this.penColor = {};
      this.visible = 0;
      this.rowLock = 0;
      this.columnLock = 0;
      this.priority = 0;
      this.relativePositioning = 0;
      this.anchorVertical = 0;
      this.anchorHorizontal = 0;
      this.anchorPoint = 0;
      this.rowCount = 1;
      this.virtualRowCount = this.rowCount + 1;
      this.columnCount = 41;
      this.windowStyle = 0;
      this.penStyle = 0;
    };
    Cea708Window.prototype.getText = function() {
      return this.rows.join("\n");
    };
    Cea708Window.prototype.clearText = function() {
      this.rows = [""];
      this.rowIdx = 0;
    };
    Cea708Window.prototype.newLine = function(pts) {
      if (this.rows.length >= this.virtualRowCount && typeof this.beforeRowOverflow === "function") {
        this.beforeRowOverflow(pts);
      }
      if (this.rows.length > 0) {
        this.rows.push("");
        this.rowIdx++;
      }
      while (this.rows.length > this.virtualRowCount) {
        this.rows.shift();
        this.rowIdx--;
      }
    };
    Cea708Window.prototype.isEmpty = function() {
      if (this.rows.length === 0) {
        return true;
      } else if (this.rows.length === 1) {
        return this.rows[0] === "";
      }
      return false;
    };
    Cea708Window.prototype.addText = function(text) {
      this.rows[this.rowIdx] += text;
    };
    Cea708Window.prototype.backspace = function() {
      if (!this.isEmpty()) {
        var row = this.rows[this.rowIdx];
        this.rows[this.rowIdx] = row.substr(0, row.length - 1);
      }
    };
    var Cea708Service = function Cea708Service2(serviceNum, encoding, stream) {
      this.serviceNum = serviceNum;
      this.text = "";
      this.currentWindow = new Cea708Window(-1);
      this.windows = [];
      this.stream = stream;
      if (typeof encoding === "string") {
        this.createTextDecoder(encoding);
      }
    };
    Cea708Service.prototype.init = function(pts, beforeRowOverflow) {
      this.startPts = pts;
      for (var win = 0; win < 8; win++) {
        this.windows[win] = new Cea708Window(win);
        if (typeof beforeRowOverflow === "function") {
          this.windows[win].beforeRowOverflow = beforeRowOverflow;
        }
      }
    };
    Cea708Service.prototype.setCurrentWindow = function(windowNum) {
      this.currentWindow = this.windows[windowNum];
    };
    Cea708Service.prototype.createTextDecoder = function(encoding) {
      if (typeof TextDecoder === "undefined") {
        this.stream.trigger("log", {
          level: "warn",
          message: "The `encoding` option is unsupported without TextDecoder support"
        });
      } else {
        try {
          this.textDecoder_ = new TextDecoder(encoding);
        } catch (error) {
          this.stream.trigger("log", {
            level: "warn",
            message: "TextDecoder could not be created with " + encoding + " encoding. " + error
          });
        }
      }
    };
    var Cea708Stream = function Cea708Stream2(options) {
      options = options || {};
      Cea708Stream2.prototype.init.call(this);
      var self2 = this;
      var captionServices = options.captionServices || {};
      var captionServiceEncodings = {};
      var serviceProps;
      Object.keys(captionServices).forEach(function(serviceName) {
        serviceProps = captionServices[serviceName];
        if (/^SERVICE/.test(serviceName)) {
          captionServiceEncodings[serviceName] = serviceProps.encoding;
        }
      });
      this.serviceEncodings = captionServiceEncodings;
      this.current708Packet = null;
      this.services = {};
      this.push = function(packet) {
        if (packet.type === 3) {
          self2.new708Packet();
          self2.add708Bytes(packet);
        } else {
          if (self2.current708Packet === null) {
            self2.new708Packet();
          }
          self2.add708Bytes(packet);
        }
      };
    };
    Cea708Stream.prototype = new Stream();
    Cea708Stream.prototype.new708Packet = function() {
      if (this.current708Packet !== null) {
        this.push708Packet();
      }
      this.current708Packet = {
        data: [],
        ptsVals: []
      };
    };
    Cea708Stream.prototype.add708Bytes = function(packet) {
      var data = packet.ccData;
      var byte0 = data >>> 8;
      var byte1 = data & 255;
      this.current708Packet.ptsVals.push(packet.pts);
      this.current708Packet.data.push(byte0);
      this.current708Packet.data.push(byte1);
    };
    Cea708Stream.prototype.push708Packet = function() {
      var packet708 = this.current708Packet;
      var packetData = packet708.data;
      var serviceNum = null;
      var blockSize = null;
      var i = 0;
      var b = packetData[i++];
      packet708.seq = b >> 6;
      packet708.sizeCode = b & 63;
      for (; i < packetData.length; i++) {
        b = packetData[i++];
        serviceNum = b >> 5;
        blockSize = b & 31;
        if (serviceNum === 7 && blockSize > 0) {
          b = packetData[i++];
          serviceNum = b;
        }
        this.pushServiceBlock(serviceNum, i, blockSize);
        if (blockSize > 0) {
          i += blockSize - 1;
        }
      }
    };
    Cea708Stream.prototype.pushServiceBlock = function(serviceNum, start, size) {
      var b;
      var i = start;
      var packetData = this.current708Packet.data;
      var service = this.services[serviceNum];
      if (!service) {
        service = this.initService(serviceNum, i);
      }
      for (; i < start + size && i < packetData.length; i++) {
        b = packetData[i];
        if (within708TextBlock(b)) {
          i = this.handleText(i, service);
        } else if (b === 24) {
          i = this.multiByteCharacter(i, service);
        } else if (b === 16) {
          i = this.extendedCommands(i, service);
        } else if (128 <= b && b <= 135) {
          i = this.setCurrentWindow(i, service);
        } else if (152 <= b && b <= 159) {
          i = this.defineWindow(i, service);
        } else if (b === 136) {
          i = this.clearWindows(i, service);
        } else if (b === 140) {
          i = this.deleteWindows(i, service);
        } else if (b === 137) {
          i = this.displayWindows(i, service);
        } else if (b === 138) {
          i = this.hideWindows(i, service);
        } else if (b === 139) {
          i = this.toggleWindows(i, service);
        } else if (b === 151) {
          i = this.setWindowAttributes(i, service);
        } else if (b === 144) {
          i = this.setPenAttributes(i, service);
        } else if (b === 145) {
          i = this.setPenColor(i, service);
        } else if (b === 146) {
          i = this.setPenLocation(i, service);
        } else if (b === 143) {
          service = this.reset(i, service);
        } else if (b === 8) {
          service.currentWindow.backspace();
        } else if (b === 12) {
          service.currentWindow.clearText();
        } else if (b === 13) {
          service.currentWindow.pendingNewLine = true;
        } else if (b === 14) {
          service.currentWindow.clearText();
        } else if (b === 141) {
          i++;
        } else if (b === 142) {
        } else if (b === 3) {
        } else if (b === 0) {
        } else {
        }
      }
    };
    Cea708Stream.prototype.extendedCommands = function(i, service) {
      var packetData = this.current708Packet.data;
      var b = packetData[++i];
      if (within708TextBlock(b)) {
        i = this.handleText(i, service, {
          isExtended: true
        });
      } else {
      }
      return i;
    };
    Cea708Stream.prototype.getPts = function(byteIndex) {
      return this.current708Packet.ptsVals[Math.floor(byteIndex / 2)];
    };
    Cea708Stream.prototype.initService = function(serviceNum, i) {
      var serviceName = "SERVICE" + serviceNum;
      var self2 = this;
      var serviceName;
      var encoding;
      if (serviceName in this.serviceEncodings) {
        encoding = this.serviceEncodings[serviceName];
      }
      this.services[serviceNum] = new Cea708Service(serviceNum, encoding, self2);
      this.services[serviceNum].init(this.getPts(i), function(pts) {
        self2.flushDisplayed(pts, self2.services[serviceNum]);
      });
      return this.services[serviceNum];
    };
    Cea708Stream.prototype.handleText = function(i, service, options) {
      var isExtended = options && options.isExtended;
      var isMultiByte = options && options.isMultiByte;
      var packetData = this.current708Packet.data;
      var extended = isExtended ? 4096 : 0;
      var currentByte = packetData[i];
      var nextByte = packetData[i + 1];
      var win = service.currentWindow;
      var char;
      var charCodeArray;
      function toHexString(byteArray) {
        return byteArray.map(function(byte) {
          return ("0" + (byte & 255).toString(16)).slice(-2);
        }).join("");
      }
      ;
      if (isMultiByte) {
        charCodeArray = [currentByte, nextByte];
        i++;
      } else {
        charCodeArray = [currentByte];
      }
      if (service.textDecoder_ && !isExtended) {
        char = service.textDecoder_.decode(new Uint8Array(charCodeArray));
      } else {
        if (isMultiByte) {
          var unicode = toHexString(charCodeArray);
          char = String.fromCharCode(parseInt(unicode, 16));
        } else {
          char = get708CharFromCode(extended | currentByte);
        }
      }
      if (win.pendingNewLine && !win.isEmpty()) {
        win.newLine(this.getPts(i));
      }
      win.pendingNewLine = false;
      win.addText(char);
      return i;
    };
    Cea708Stream.prototype.multiByteCharacter = function(i, service) {
      var packetData = this.current708Packet.data;
      var firstByte = packetData[i + 1];
      var secondByte = packetData[i + 2];
      if (within708TextBlock(firstByte) && within708TextBlock(secondByte)) {
        i = this.handleText(++i, service, {
          isMultiByte: true
        });
      } else {
      }
      return i;
    };
    Cea708Stream.prototype.setCurrentWindow = function(i, service) {
      var packetData = this.current708Packet.data;
      var b = packetData[i];
      var windowNum = b & 7;
      service.setCurrentWindow(windowNum);
      return i;
    };
    Cea708Stream.prototype.defineWindow = function(i, service) {
      var packetData = this.current708Packet.data;
      var b = packetData[i];
      var windowNum = b & 7;
      service.setCurrentWindow(windowNum);
      var win = service.currentWindow;
      b = packetData[++i];
      win.visible = (b & 32) >> 5;
      win.rowLock = (b & 16) >> 4;
      win.columnLock = (b & 8) >> 3;
      win.priority = b & 7;
      b = packetData[++i];
      win.relativePositioning = (b & 128) >> 7;
      win.anchorVertical = b & 127;
      b = packetData[++i];
      win.anchorHorizontal = b;
      b = packetData[++i];
      win.anchorPoint = (b & 240) >> 4;
      win.rowCount = b & 15;
      b = packetData[++i];
      win.columnCount = b & 63;
      b = packetData[++i];
      win.windowStyle = (b & 56) >> 3;
      win.penStyle = b & 7;
      win.virtualRowCount = win.rowCount + 1;
      return i;
    };
    Cea708Stream.prototype.setWindowAttributes = function(i, service) {
      var packetData = this.current708Packet.data;
      var b = packetData[i];
      var winAttr = service.currentWindow.winAttr;
      b = packetData[++i];
      winAttr.fillOpacity = (b & 192) >> 6;
      winAttr.fillRed = (b & 48) >> 4;
      winAttr.fillGreen = (b & 12) >> 2;
      winAttr.fillBlue = b & 3;
      b = packetData[++i];
      winAttr.borderType = (b & 192) >> 6;
      winAttr.borderRed = (b & 48) >> 4;
      winAttr.borderGreen = (b & 12) >> 2;
      winAttr.borderBlue = b & 3;
      b = packetData[++i];
      winAttr.borderType += (b & 128) >> 5;
      winAttr.wordWrap = (b & 64) >> 6;
      winAttr.printDirection = (b & 48) >> 4;
      winAttr.scrollDirection = (b & 12) >> 2;
      winAttr.justify = b & 3;
      b = packetData[++i];
      winAttr.effectSpeed = (b & 240) >> 4;
      winAttr.effectDirection = (b & 12) >> 2;
      winAttr.displayEffect = b & 3;
      return i;
    };
    Cea708Stream.prototype.flushDisplayed = function(pts, service) {
      var displayedText = [];
      for (var winId = 0; winId < 8; winId++) {
        if (service.windows[winId].visible && !service.windows[winId].isEmpty()) {
          displayedText.push(service.windows[winId].getText());
        }
      }
      service.endPts = pts;
      service.text = displayedText.join("\n\n");
      this.pushCaption(service);
      service.startPts = pts;
    };
    Cea708Stream.prototype.pushCaption = function(service) {
      if (service.text !== "") {
        this.trigger("data", {
          startPts: service.startPts,
          endPts: service.endPts,
          text: service.text,
          stream: "cc708_" + service.serviceNum
        });
        service.text = "";
        service.startPts = service.endPts;
      }
    };
    Cea708Stream.prototype.displayWindows = function(i, service) {
      var packetData = this.current708Packet.data;
      var b = packetData[++i];
      var pts = this.getPts(i);
      this.flushDisplayed(pts, service);
      for (var winId = 0; winId < 8; winId++) {
        if (b & 1 << winId) {
          service.windows[winId].visible = 1;
        }
      }
      return i;
    };
    Cea708Stream.prototype.hideWindows = function(i, service) {
      var packetData = this.current708Packet.data;
      var b = packetData[++i];
      var pts = this.getPts(i);
      this.flushDisplayed(pts, service);
      for (var winId = 0; winId < 8; winId++) {
        if (b & 1 << winId) {
          service.windows[winId].visible = 0;
        }
      }
      return i;
    };
    Cea708Stream.prototype.toggleWindows = function(i, service) {
      var packetData = this.current708Packet.data;
      var b = packetData[++i];
      var pts = this.getPts(i);
      this.flushDisplayed(pts, service);
      for (var winId = 0; winId < 8; winId++) {
        if (b & 1 << winId) {
          service.windows[winId].visible ^= 1;
        }
      }
      return i;
    };
    Cea708Stream.prototype.clearWindows = function(i, service) {
      var packetData = this.current708Packet.data;
      var b = packetData[++i];
      var pts = this.getPts(i);
      this.flushDisplayed(pts, service);
      for (var winId = 0; winId < 8; winId++) {
        if (b & 1 << winId) {
          service.windows[winId].clearText();
        }
      }
      return i;
    };
    Cea708Stream.prototype.deleteWindows = function(i, service) {
      var packetData = this.current708Packet.data;
      var b = packetData[++i];
      var pts = this.getPts(i);
      this.flushDisplayed(pts, service);
      for (var winId = 0; winId < 8; winId++) {
        if (b & 1 << winId) {
          service.windows[winId].reset();
        }
      }
      return i;
    };
    Cea708Stream.prototype.setPenAttributes = function(i, service) {
      var packetData = this.current708Packet.data;
      var b = packetData[i];
      var penAttr = service.currentWindow.penAttr;
      b = packetData[++i];
      penAttr.textTag = (b & 240) >> 4;
      penAttr.offset = (b & 12) >> 2;
      penAttr.penSize = b & 3;
      b = packetData[++i];
      penAttr.italics = (b & 128) >> 7;
      penAttr.underline = (b & 64) >> 6;
      penAttr.edgeType = (b & 56) >> 3;
      penAttr.fontStyle = b & 7;
      return i;
    };
    Cea708Stream.prototype.setPenColor = function(i, service) {
      var packetData = this.current708Packet.data;
      var b = packetData[i];
      var penColor = service.currentWindow.penColor;
      b = packetData[++i];
      penColor.fgOpacity = (b & 192) >> 6;
      penColor.fgRed = (b & 48) >> 4;
      penColor.fgGreen = (b & 12) >> 2;
      penColor.fgBlue = b & 3;
      b = packetData[++i];
      penColor.bgOpacity = (b & 192) >> 6;
      penColor.bgRed = (b & 48) >> 4;
      penColor.bgGreen = (b & 12) >> 2;
      penColor.bgBlue = b & 3;
      b = packetData[++i];
      penColor.edgeRed = (b & 48) >> 4;
      penColor.edgeGreen = (b & 12) >> 2;
      penColor.edgeBlue = b & 3;
      return i;
    };
    Cea708Stream.prototype.setPenLocation = function(i, service) {
      var packetData = this.current708Packet.data;
      var b = packetData[i];
      var penLoc = service.currentWindow.penLoc;
      service.currentWindow.pendingNewLine = true;
      b = packetData[++i];
      penLoc.row = b & 15;
      b = packetData[++i];
      penLoc.column = b & 63;
      return i;
    };
    Cea708Stream.prototype.reset = function(i, service) {
      var pts = this.getPts(i);
      this.flushDisplayed(pts, service);
      return this.initService(service.serviceNum, i);
    };
    var CHARACTER_TRANSLATION = {
      42: 225,
      // á
      92: 233,
      // é
      94: 237,
      // í
      95: 243,
      // ó
      96: 250,
      // ú
      123: 231,
      // ç
      124: 247,
      // ÷
      125: 209,
      // Ñ
      126: 241,
      // ñ
      127: 9608,
      // █
      304: 174,
      // ®
      305: 176,
      // °
      306: 189,
      // ½
      307: 191,
      // ¿
      308: 8482,
      // ™
      309: 162,
      // ¢
      310: 163,
      // £
      311: 9834,
      // ♪
      312: 224,
      // à
      313: 160,
      //
      314: 232,
      // è
      315: 226,
      // â
      316: 234,
      // ê
      317: 238,
      // î
      318: 244,
      // ô
      319: 251,
      // û
      544: 193,
      // Á
      545: 201,
      // É
      546: 211,
      // Ó
      547: 218,
      // Ú
      548: 220,
      // Ü
      549: 252,
      // ü
      550: 8216,
      // ‘
      551: 161,
      // ¡
      552: 42,
      // *
      553: 39,
      // '
      554: 8212,
      // —
      555: 169,
      // ©
      556: 8480,
      // ℠
      557: 8226,
      // •
      558: 8220,
      // “
      559: 8221,
      // ”
      560: 192,
      // À
      561: 194,
      // Â
      562: 199,
      // Ç
      563: 200,
      // È
      564: 202,
      // Ê
      565: 203,
      // Ë
      566: 235,
      // ë
      567: 206,
      // Î
      568: 207,
      // Ï
      569: 239,
      // ï
      570: 212,
      // Ô
      571: 217,
      // Ù
      572: 249,
      // ù
      573: 219,
      // Û
      574: 171,
      // «
      575: 187,
      // »
      800: 195,
      // Ã
      801: 227,
      // ã
      802: 205,
      // Í
      803: 204,
      // Ì
      804: 236,
      // ì
      805: 210,
      // Ò
      806: 242,
      // ò
      807: 213,
      // Õ
      808: 245,
      // õ
      809: 123,
      // {
      810: 125,
      // }
      811: 92,
      // \
      812: 94,
      // ^
      813: 95,
      // _
      814: 124,
      // |
      815: 126,
      // ~
      816: 196,
      // Ä
      817: 228,
      // ä
      818: 214,
      // Ö
      819: 246,
      // ö
      820: 223,
      // ß
      821: 165,
      // ¥
      822: 164,
      // ¤
      823: 9474,
      // │
      824: 197,
      // Å
      825: 229,
      // å
      826: 216,
      // Ø
      827: 248,
      // ø
      828: 9484,
      // ┌
      829: 9488,
      // ┐
      830: 9492,
      // └
      831: 9496
      // ┘
    };
    var getCharFromCode = function getCharFromCode2(code) {
      if (code === null) {
        return "";
      }
      code = CHARACTER_TRANSLATION[code] || code;
      return String.fromCharCode(code);
    };
    var BOTTOM_ROW = 14;
    var ROWS = [4352, 4384, 4608, 4640, 5376, 5408, 5632, 5664, 5888, 5920, 4096, 4864, 4896, 5120, 5152];
    var createDisplayBuffer = function createDisplayBuffer2() {
      var result = [], i = BOTTOM_ROW + 1;
      while (i--) {
        result.push({
          text: "",
          indent: 0,
          offset: 0
        });
      }
      return result;
    };
    var Cea608Stream = function Cea608Stream2(field, dataChannel) {
      Cea608Stream2.prototype.init.call(this);
      this.field_ = field || 0;
      this.dataChannel_ = dataChannel || 0;
      this.name_ = "CC" + ((this.field_ << 1 | this.dataChannel_) + 1);
      this.setConstants();
      this.reset();
      this.push = function(packet) {
        var data, swap, char0, char1, text;
        data = packet.ccData & 32639;
        if (data === this.lastControlCode_) {
          this.lastControlCode_ = null;
          return;
        }
        if ((data & 61440) === 4096) {
          this.lastControlCode_ = data;
        } else if (data !== this.PADDING_) {
          this.lastControlCode_ = null;
        }
        char0 = data >>> 8;
        char1 = data & 255;
        if (data === this.PADDING_) {
          return;
        } else if (data === this.RESUME_CAPTION_LOADING_) {
          this.mode_ = "popOn";
        } else if (data === this.END_OF_CAPTION_) {
          this.mode_ = "popOn";
          this.clearFormatting(packet.pts);
          this.flushDisplayed(packet.pts);
          swap = this.displayed_;
          this.displayed_ = this.nonDisplayed_;
          this.nonDisplayed_ = swap;
          this.startPts_ = packet.pts;
        } else if (data === this.ROLL_UP_2_ROWS_) {
          this.rollUpRows_ = 2;
          this.setRollUp(packet.pts);
        } else if (data === this.ROLL_UP_3_ROWS_) {
          this.rollUpRows_ = 3;
          this.setRollUp(packet.pts);
        } else if (data === this.ROLL_UP_4_ROWS_) {
          this.rollUpRows_ = 4;
          this.setRollUp(packet.pts);
        } else if (data === this.CARRIAGE_RETURN_) {
          this.clearFormatting(packet.pts);
          this.flushDisplayed(packet.pts);
          this.shiftRowsUp_();
          this.startPts_ = packet.pts;
        } else if (data === this.BACKSPACE_) {
          if (this.mode_ === "popOn") {
            this.nonDisplayed_[this.row_].text = this.nonDisplayed_[this.row_].text.slice(0, -1);
          } else {
            this.displayed_[this.row_].text = this.displayed_[this.row_].text.slice(0, -1);
          }
        } else if (data === this.ERASE_DISPLAYED_MEMORY_) {
          this.flushDisplayed(packet.pts);
          this.displayed_ = createDisplayBuffer();
        } else if (data === this.ERASE_NON_DISPLAYED_MEMORY_) {
          this.nonDisplayed_ = createDisplayBuffer();
        } else if (data === this.RESUME_DIRECT_CAPTIONING_) {
          if (this.mode_ !== "paintOn") {
            this.flushDisplayed(packet.pts);
            this.displayed_ = createDisplayBuffer();
          }
          this.mode_ = "paintOn";
          this.startPts_ = packet.pts;
        } else if (this.isSpecialCharacter(char0, char1)) {
          char0 = (char0 & 3) << 8;
          text = getCharFromCode(char0 | char1);
          this[this.mode_](packet.pts, text);
          this.column_++;
        } else if (this.isExtCharacter(char0, char1)) {
          if (this.mode_ === "popOn") {
            this.nonDisplayed_[this.row_].text = this.nonDisplayed_[this.row_].text.slice(0, -1);
          } else {
            this.displayed_[this.row_].text = this.displayed_[this.row_].text.slice(0, -1);
          }
          char0 = (char0 & 3) << 8;
          text = getCharFromCode(char0 | char1);
          this[this.mode_](packet.pts, text);
          this.column_++;
        } else if (this.isMidRowCode(char0, char1)) {
          this.clearFormatting(packet.pts);
          this[this.mode_](packet.pts, " ");
          this.column_++;
          if ((char1 & 14) === 14) {
            this.addFormatting(packet.pts, ["i"]);
          }
          if ((char1 & 1) === 1) {
            this.addFormatting(packet.pts, ["u"]);
          }
        } else if (this.isOffsetControlCode(char0, char1)) {
          var offset = char1 & 3;
          this.nonDisplayed_[this.row_].offset = offset;
          this.column_ += offset;
        } else if (this.isPAC(char0, char1)) {
          var row = ROWS.indexOf(data & 7968);
          if (this.mode_ === "rollUp") {
            if (row - this.rollUpRows_ + 1 < 0) {
              row = this.rollUpRows_ - 1;
            }
            this.setRollUp(packet.pts, row);
          }
          if (row !== this.row_ && row >= 0 && row <= 14) {
            this.clearFormatting(packet.pts);
            this.row_ = row;
          }
          if (char1 & 1 && this.formatting_.indexOf("u") === -1) {
            this.addFormatting(packet.pts, ["u"]);
          }
          if ((data & 16) === 16) {
            var indentations = (data & 14) >> 1;
            this.column_ = indentations * 4;
            this.nonDisplayed_[this.row_].indent += indentations;
          }
          if (this.isColorPAC(char1)) {
            if ((char1 & 14) === 14) {
              this.addFormatting(packet.pts, ["i"]);
            }
          }
        } else if (this.isNormalChar(char0)) {
          if (char1 === 0) {
            char1 = null;
          }
          text = getCharFromCode(char0);
          text += getCharFromCode(char1);
          this[this.mode_](packet.pts, text);
          this.column_ += text.length;
        }
      };
    };
    Cea608Stream.prototype = new Stream();
    Cea608Stream.prototype.flushDisplayed = function(pts) {
      var _this = this;
      var logWarning = function logWarning2(index) {
        _this.trigger("log", {
          level: "warn",
          message: "Skipping a malformed 608 caption at index " + index + "."
        });
      };
      var content = [];
      this.displayed_.forEach(function(row, i) {
        if (row && row.text && row.text.length) {
          try {
            row.text = row.text.trim();
          } catch (e) {
            logWarning(i);
          }
          if (row.text.length) {
            content.push({
              // The text to be displayed in the caption from this specific row, with whitespace removed.
              text: row.text,
              // Value between 1 and 15 representing the PAC row used to calculate line height.
              line: i + 1,
              // A number representing the indent position by percentage (CEA-608 PAC indent code).
              // The value will be a number between 10 and 80. Offset is used to add an aditional
              // value to the position if necessary.
              position: 10 + Math.min(70, row.indent * 10) + row.offset * 2.5
            });
          }
        } else if (row === void 0 || row === null) {
          logWarning(i);
        }
      });
      if (content.length) {
        this.trigger("data", {
          startPts: this.startPts_,
          endPts: pts,
          content,
          stream: this.name_
        });
      }
    };
    Cea608Stream.prototype.reset = function() {
      this.mode_ = "popOn";
      this.topRow_ = 0;
      this.startPts_ = 0;
      this.displayed_ = createDisplayBuffer();
      this.nonDisplayed_ = createDisplayBuffer();
      this.lastControlCode_ = null;
      this.column_ = 0;
      this.row_ = BOTTOM_ROW;
      this.rollUpRows_ = 2;
      this.formatting_ = [];
    };
    Cea608Stream.prototype.setConstants = function() {
      if (this.dataChannel_ === 0) {
        this.BASE_ = 16;
        this.EXT_ = 17;
        this.CONTROL_ = (20 | this.field_) << 8;
        this.OFFSET_ = 23;
      } else if (this.dataChannel_ === 1) {
        this.BASE_ = 24;
        this.EXT_ = 25;
        this.CONTROL_ = (28 | this.field_) << 8;
        this.OFFSET_ = 31;
      }
      this.PADDING_ = 0;
      this.RESUME_CAPTION_LOADING_ = this.CONTROL_ | 32;
      this.END_OF_CAPTION_ = this.CONTROL_ | 47;
      this.ROLL_UP_2_ROWS_ = this.CONTROL_ | 37;
      this.ROLL_UP_3_ROWS_ = this.CONTROL_ | 38;
      this.ROLL_UP_4_ROWS_ = this.CONTROL_ | 39;
      this.CARRIAGE_RETURN_ = this.CONTROL_ | 45;
      this.RESUME_DIRECT_CAPTIONING_ = this.CONTROL_ | 41;
      this.BACKSPACE_ = this.CONTROL_ | 33;
      this.ERASE_DISPLAYED_MEMORY_ = this.CONTROL_ | 44;
      this.ERASE_NON_DISPLAYED_MEMORY_ = this.CONTROL_ | 46;
    };
    Cea608Stream.prototype.isSpecialCharacter = function(char0, char1) {
      return char0 === this.EXT_ && char1 >= 48 && char1 <= 63;
    };
    Cea608Stream.prototype.isExtCharacter = function(char0, char1) {
      return (char0 === this.EXT_ + 1 || char0 === this.EXT_ + 2) && char1 >= 32 && char1 <= 63;
    };
    Cea608Stream.prototype.isMidRowCode = function(char0, char1) {
      return char0 === this.EXT_ && char1 >= 32 && char1 <= 47;
    };
    Cea608Stream.prototype.isOffsetControlCode = function(char0, char1) {
      return char0 === this.OFFSET_ && char1 >= 33 && char1 <= 35;
    };
    Cea608Stream.prototype.isPAC = function(char0, char1) {
      return char0 >= this.BASE_ && char0 < this.BASE_ + 8 && char1 >= 64 && char1 <= 127;
    };
    Cea608Stream.prototype.isColorPAC = function(char1) {
      return char1 >= 64 && char1 <= 79 || char1 >= 96 && char1 <= 127;
    };
    Cea608Stream.prototype.isNormalChar = function(char) {
      return char >= 32 && char <= 127;
    };
    Cea608Stream.prototype.setRollUp = function(pts, newBaseRow) {
      if (this.mode_ !== "rollUp") {
        this.row_ = BOTTOM_ROW;
        this.mode_ = "rollUp";
        this.flushDisplayed(pts);
        this.nonDisplayed_ = createDisplayBuffer();
        this.displayed_ = createDisplayBuffer();
      }
      if (newBaseRow !== void 0 && newBaseRow !== this.row_) {
        for (var i = 0; i < this.rollUpRows_; i++) {
          this.displayed_[newBaseRow - i] = this.displayed_[this.row_ - i];
          this.displayed_[this.row_ - i] = {
            text: "",
            indent: 0,
            offset: 0
          };
        }
      }
      if (newBaseRow === void 0) {
        newBaseRow = this.row_;
      }
      this.topRow_ = newBaseRow - this.rollUpRows_ + 1;
    };
    Cea608Stream.prototype.addFormatting = function(pts, format) {
      this.formatting_ = this.formatting_.concat(format);
      var text = format.reduce(function(text2, format2) {
        return text2 + "<" + format2 + ">";
      }, "");
      this[this.mode_](pts, text);
    };
    Cea608Stream.prototype.clearFormatting = function(pts) {
      if (!this.formatting_.length) {
        return;
      }
      var text = this.formatting_.reverse().reduce(function(text2, format) {
        return text2 + "</" + format + ">";
      }, "");
      this.formatting_ = [];
      this[this.mode_](pts, text);
    };
    Cea608Stream.prototype.popOn = function(pts, text) {
      var baseRow = this.nonDisplayed_[this.row_].text;
      baseRow += text;
      this.nonDisplayed_[this.row_].text = baseRow;
    };
    Cea608Stream.prototype.rollUp = function(pts, text) {
      var baseRow = this.displayed_[this.row_].text;
      baseRow += text;
      this.displayed_[this.row_].text = baseRow;
    };
    Cea608Stream.prototype.shiftRowsUp_ = function() {
      var i;
      for (i = 0; i < this.topRow_; i++) {
        this.displayed_[i] = {
          text: "",
          indent: 0,
          offset: 0
        };
      }
      for (i = this.row_ + 1; i < BOTTOM_ROW + 1; i++) {
        this.displayed_[i] = {
          text: "",
          indent: 0,
          offset: 0
        };
      }
      for (i = this.topRow_; i < this.row_; i++) {
        this.displayed_[i] = this.displayed_[i + 1];
      }
      this.displayed_[this.row_] = {
        text: "",
        indent: 0,
        offset: 0
      };
    };
    Cea608Stream.prototype.paintOn = function(pts, text) {
      var baseRow = this.displayed_[this.row_].text;
      baseRow += text;
      this.displayed_[this.row_].text = baseRow;
    };
    module.exports = {
      CaptionStream,
      Cea608Stream,
      Cea708Stream
    };
  }
});

// node_modules/mux.js/es/m2ts/stream-types.js
var require_stream_types = __commonJS({
  "node_modules/mux.js/es/m2ts/stream-types.js"(exports, module) {
    "use strict";
    module.exports = {
      H264_STREAM_TYPE: 27,
      ADTS_STREAM_TYPE: 15,
      METADATA_STREAM_TYPE: 21
    };
  }
});

// node_modules/mux.js/es/m2ts/timestamp-rollover-stream.js
var require_timestamp_rollover_stream = __commonJS({
  "node_modules/mux.js/es/m2ts/timestamp-rollover-stream.js"(exports, module) {
    "use strict";
    var Stream = require_stream();
    var MAX_TS = 8589934592;
    var RO_THRESH = 4294967296;
    var TYPE_SHARED = "shared";
    var handleRollover = function handleRollover2(value, reference) {
      var direction = 1;
      if (value > reference) {
        direction = -1;
      }
      while (Math.abs(reference - value) > RO_THRESH) {
        value += direction * MAX_TS;
      }
      return value;
    };
    var TimestampRolloverStream = function TimestampRolloverStream2(type) {
      var lastDTS, referenceDTS;
      TimestampRolloverStream2.prototype.init.call(this);
      this.type_ = type || TYPE_SHARED;
      this.push = function(data) {
        if (data.type === "metadata") {
          this.trigger("data", data);
          return;
        }
        if (this.type_ !== TYPE_SHARED && data.type !== this.type_) {
          return;
        }
        if (referenceDTS === void 0) {
          referenceDTS = data.dts;
        }
        data.dts = handleRollover(data.dts, referenceDTS);
        data.pts = handleRollover(data.pts, referenceDTS);
        lastDTS = data.dts;
        this.trigger("data", data);
      };
      this.flush = function() {
        referenceDTS = lastDTS;
        this.trigger("done");
      };
      this.endTimeline = function() {
        this.flush();
        this.trigger("endedtimeline");
      };
      this.discontinuity = function() {
        referenceDTS = void 0;
        lastDTS = void 0;
      };
      this.reset = function() {
        this.discontinuity();
        this.trigger("reset");
      };
    };
    TimestampRolloverStream.prototype = new Stream();
    module.exports = {
      TimestampRolloverStream,
      handleRollover
    };
  }
});

// node_modules/mux.js/es/m2ts/metadata-stream.js
var require_metadata_stream = __commonJS({
  "node_modules/mux.js/es/m2ts/metadata-stream.js"(exports, module) {
    "use strict";
    var Stream = require_stream();
    var StreamTypes = require_stream_types();
    var id3 = require_parse_id3();
    var _MetadataStream;
    _MetadataStream = function MetadataStream(options) {
      var settings = {
        // the bytes of the program-level descriptor field in MP2T
        // see ISO/IEC 13818-1:2013 (E), section 2.6 "Program and
        // program element descriptors"
        descriptor: options && options.descriptor
      }, tagSize = 0, buffer = [], bufferSize = 0, i;
      _MetadataStream.prototype.init.call(this);
      this.dispatchType = StreamTypes.METADATA_STREAM_TYPE.toString(16);
      if (settings.descriptor) {
        for (i = 0; i < settings.descriptor.length; i++) {
          this.dispatchType += ("00" + settings.descriptor[i].toString(16)).slice(-2);
        }
      }
      this.push = function(chunk) {
        var tag, frameStart, frameSize, frame, i2, frameHeader;
        if (chunk.type !== "timed-metadata") {
          return;
        }
        if (chunk.dataAlignmentIndicator) {
          bufferSize = 0;
          buffer.length = 0;
        }
        if (buffer.length === 0 && (chunk.data.length < 10 || chunk.data[0] !== "I".charCodeAt(0) || chunk.data[1] !== "D".charCodeAt(0) || chunk.data[2] !== "3".charCodeAt(0))) {
          this.trigger("log", {
            level: "warn",
            message: "Skipping unrecognized metadata packet"
          });
          return;
        }
        buffer.push(chunk);
        bufferSize += chunk.data.byteLength;
        if (buffer.length === 1) {
          tagSize = id3.parseSyncSafeInteger(chunk.data.subarray(6, 10));
          tagSize += 10;
        }
        if (bufferSize < tagSize) {
          return;
        }
        tag = {
          data: new Uint8Array(tagSize),
          frames: [],
          pts: buffer[0].pts,
          dts: buffer[0].dts
        };
        for (i2 = 0; i2 < tagSize; ) {
          tag.data.set(buffer[0].data.subarray(0, tagSize - i2), i2);
          i2 += buffer[0].data.byteLength;
          bufferSize -= buffer[0].data.byteLength;
          buffer.shift();
        }
        frameStart = 10;
        if (tag.data[5] & 64) {
          frameStart += 4;
          frameStart += id3.parseSyncSafeInteger(tag.data.subarray(10, 14));
          tagSize -= id3.parseSyncSafeInteger(tag.data.subarray(16, 20));
        }
        do {
          frameSize = id3.parseSyncSafeInteger(tag.data.subarray(frameStart + 4, frameStart + 8));
          if (frameSize < 1) {
            this.trigger("log", {
              level: "warn",
              message: "Malformed ID3 frame encountered. Skipping remaining metadata parsing."
            });
            break;
          }
          frameHeader = String.fromCharCode(tag.data[frameStart], tag.data[frameStart + 1], tag.data[frameStart + 2], tag.data[frameStart + 3]);
          frame = {
            id: frameHeader,
            data: tag.data.subarray(frameStart + 10, frameStart + frameSize + 10)
          };
          frame.key = frame.id;
          if (id3.frameParsers[frame.id]) {
            id3.frameParsers[frame.id](frame);
          } else if (frame.id[0] === "T") {
            id3.frameParsers["T*"](frame);
          } else if (frame.id[0] === "W") {
            id3.frameParsers["W*"](frame);
          }
          if (frame.owner === "com.apple.streaming.transportStreamTimestamp") {
            var d = frame.data, size = (d[3] & 1) << 30 | d[4] << 22 | d[5] << 14 | d[6] << 6 | d[7] >>> 2;
            size *= 4;
            size += d[7] & 3;
            frame.timeStamp = size;
            if (tag.pts === void 0 && tag.dts === void 0) {
              tag.pts = frame.timeStamp;
              tag.dts = frame.timeStamp;
            }
            this.trigger("timestamp", frame);
          }
          tag.frames.push(frame);
          frameStart += 10;
          frameStart += frameSize;
        } while (frameStart < tagSize);
        this.trigger("data", tag);
      };
    };
    _MetadataStream.prototype = new Stream();
    module.exports = _MetadataStream;
  }
});

// node_modules/mux.js/es/m2ts/m2ts.js
var require_m2ts = __commonJS({
  "node_modules/mux.js/es/m2ts/m2ts.js"(exports, module) {
    "use strict";
    var Stream = require_stream();
    var CaptionStream = require_caption_stream();
    var StreamTypes = require_stream_types();
    var TimestampRolloverStream = require_timestamp_rollover_stream().TimestampRolloverStream;
    var _TransportPacketStream;
    var _TransportParseStream;
    var _ElementaryStream;
    var MP2T_PACKET_LENGTH = 188;
    var SYNC_BYTE = 71;
    _TransportPacketStream = function TransportPacketStream() {
      var buffer = new Uint8Array(MP2T_PACKET_LENGTH), bytesInBuffer = 0;
      _TransportPacketStream.prototype.init.call(this);
      this.push = function(bytes) {
        var startIndex = 0, endIndex = MP2T_PACKET_LENGTH, everything;
        if (bytesInBuffer) {
          everything = new Uint8Array(bytes.byteLength + bytesInBuffer);
          everything.set(buffer.subarray(0, bytesInBuffer));
          everything.set(bytes, bytesInBuffer);
          bytesInBuffer = 0;
        } else {
          everything = bytes;
        }
        while (endIndex < everything.byteLength) {
          if (everything[startIndex] === SYNC_BYTE && everything[endIndex] === SYNC_BYTE) {
            this.trigger("data", everything.subarray(startIndex, endIndex));
            startIndex += MP2T_PACKET_LENGTH;
            endIndex += MP2T_PACKET_LENGTH;
            continue;
          }
          startIndex++;
          endIndex++;
        }
        if (startIndex < everything.byteLength) {
          buffer.set(everything.subarray(startIndex), 0);
          bytesInBuffer = everything.byteLength - startIndex;
        }
      };
      this.flush = function() {
        if (bytesInBuffer === MP2T_PACKET_LENGTH && buffer[0] === SYNC_BYTE) {
          this.trigger("data", buffer);
          bytesInBuffer = 0;
        }
        this.trigger("done");
      };
      this.endTimeline = function() {
        this.flush();
        this.trigger("endedtimeline");
      };
      this.reset = function() {
        bytesInBuffer = 0;
        this.trigger("reset");
      };
    };
    _TransportPacketStream.prototype = new Stream();
    _TransportParseStream = function TransportParseStream() {
      var parsePsi, parsePat, parsePmt, self2;
      _TransportParseStream.prototype.init.call(this);
      self2 = this;
      this.packetsWaitingForPmt = [];
      this.programMapTable = void 0;
      parsePsi = function parsePsi2(payload, psi) {
        var offset = 0;
        if (psi.payloadUnitStartIndicator) {
          offset += payload[offset] + 1;
        }
        if (psi.type === "pat") {
          parsePat(payload.subarray(offset), psi);
        } else {
          parsePmt(payload.subarray(offset), psi);
        }
      };
      parsePat = function parsePat2(payload, pat) {
        pat.section_number = payload[7];
        pat.last_section_number = payload[8];
        self2.pmtPid = (payload[10] & 31) << 8 | payload[11];
        pat.pmtPid = self2.pmtPid;
      };
      parsePmt = function parsePmt2(payload, pmt) {
        var sectionLength, tableEnd, programInfoLength, offset;
        if (!(payload[5] & 1)) {
          return;
        }
        self2.programMapTable = {
          video: null,
          audio: null,
          "timed-metadata": {}
        };
        sectionLength = (payload[1] & 15) << 8 | payload[2];
        tableEnd = 3 + sectionLength - 4;
        programInfoLength = (payload[10] & 15) << 8 | payload[11];
        offset = 12 + programInfoLength;
        while (offset < tableEnd) {
          var streamType = payload[offset];
          var pid = (payload[offset + 1] & 31) << 8 | payload[offset + 2];
          if (streamType === StreamTypes.H264_STREAM_TYPE && self2.programMapTable.video === null) {
            self2.programMapTable.video = pid;
          } else if (streamType === StreamTypes.ADTS_STREAM_TYPE && self2.programMapTable.audio === null) {
            self2.programMapTable.audio = pid;
          } else if (streamType === StreamTypes.METADATA_STREAM_TYPE) {
            self2.programMapTable["timed-metadata"][pid] = streamType;
          }
          offset += ((payload[offset + 3] & 15) << 8 | payload[offset + 4]) + 5;
        }
        pmt.programMapTable = self2.programMapTable;
      };
      this.push = function(packet) {
        var result = {}, offset = 4;
        result.payloadUnitStartIndicator = !!(packet[1] & 64);
        result.pid = packet[1] & 31;
        result.pid <<= 8;
        result.pid |= packet[2];
        if ((packet[3] & 48) >>> 4 > 1) {
          offset += packet[offset] + 1;
        }
        if (result.pid === 0) {
          result.type = "pat";
          parsePsi(packet.subarray(offset), result);
          this.trigger("data", result);
        } else if (result.pid === this.pmtPid) {
          result.type = "pmt";
          parsePsi(packet.subarray(offset), result);
          this.trigger("data", result);
          while (this.packetsWaitingForPmt.length) {
            this.processPes_.apply(this, this.packetsWaitingForPmt.shift());
          }
        } else if (this.programMapTable === void 0) {
          this.packetsWaitingForPmt.push([packet, offset, result]);
        } else {
          this.processPes_(packet, offset, result);
        }
      };
      this.processPes_ = function(packet, offset, result) {
        if (result.pid === this.programMapTable.video) {
          result.streamType = StreamTypes.H264_STREAM_TYPE;
        } else if (result.pid === this.programMapTable.audio) {
          result.streamType = StreamTypes.ADTS_STREAM_TYPE;
        } else {
          result.streamType = this.programMapTable["timed-metadata"][result.pid];
        }
        result.type = "pes";
        result.data = packet.subarray(offset);
        this.trigger("data", result);
      };
    };
    _TransportParseStream.prototype = new Stream();
    _TransportParseStream.STREAM_TYPES = {
      h264: 27,
      adts: 15
    };
    _ElementaryStream = function ElementaryStream() {
      var self2 = this, segmentHadPmt = false, video = {
        data: [],
        size: 0
      }, audio = {
        data: [],
        size: 0
      }, timedMetadata = {
        data: [],
        size: 0
      }, programMapTable, parsePes = function parsePes2(payload, pes) {
        var ptsDtsFlags;
        var startPrefix = payload[0] << 16 | payload[1] << 8 | payload[2];
        pes.data = new Uint8Array();
        if (startPrefix !== 1) {
          return;
        }
        pes.packetLength = 6 + (payload[4] << 8 | payload[5]);
        pes.dataAlignmentIndicator = (payload[6] & 4) !== 0;
        ptsDtsFlags = payload[7];
        if (ptsDtsFlags & 192) {
          pes.pts = (payload[9] & 14) << 27 | (payload[10] & 255) << 20 | (payload[11] & 254) << 12 | (payload[12] & 255) << 5 | (payload[13] & 254) >>> 3;
          pes.pts *= 4;
          pes.pts += (payload[13] & 6) >>> 1;
          pes.dts = pes.pts;
          if (ptsDtsFlags & 64) {
            pes.dts = (payload[14] & 14) << 27 | (payload[15] & 255) << 20 | (payload[16] & 254) << 12 | (payload[17] & 255) << 5 | (payload[18] & 254) >>> 3;
            pes.dts *= 4;
            pes.dts += (payload[18] & 6) >>> 1;
          }
        }
        pes.data = payload.subarray(9 + payload[8]);
      }, flushStream = function flushStream2(stream, type2, forceFlush) {
        var packetData = new Uint8Array(stream.size), event = {
          type: type2
        }, i = 0, offset = 0, packetFlushable = false, fragment;
        if (!stream.data.length || stream.size < 9) {
          return;
        }
        event.trackId = stream.data[0].pid;
        for (i = 0; i < stream.data.length; i++) {
          fragment = stream.data[i];
          packetData.set(fragment.data, offset);
          offset += fragment.data.byteLength;
        }
        parsePes(packetData, event);
        packetFlushable = type2 === "video" || event.packetLength <= stream.size;
        if (forceFlush || packetFlushable) {
          stream.size = 0;
          stream.data.length = 0;
        }
        if (packetFlushable) {
          self2.trigger("data", event);
        }
      };
      _ElementaryStream.prototype.init.call(this);
      this.push = function(data) {
        ({
          pat: function pat() {
          },
          pes: function pes() {
            var stream, streamType;
            switch (data.streamType) {
              case StreamTypes.H264_STREAM_TYPE:
                stream = video;
                streamType = "video";
                break;
              case StreamTypes.ADTS_STREAM_TYPE:
                stream = audio;
                streamType = "audio";
                break;
              case StreamTypes.METADATA_STREAM_TYPE:
                stream = timedMetadata;
                streamType = "timed-metadata";
                break;
              default:
                return;
            }
            if (data.payloadUnitStartIndicator) {
              flushStream(stream, streamType, true);
            }
            stream.data.push(data);
            stream.size += data.data.byteLength;
          },
          pmt: function pmt() {
            var event = {
              type: "metadata",
              tracks: []
            };
            programMapTable = data.programMapTable;
            if (programMapTable.video !== null) {
              event.tracks.push({
                timelineStartInfo: {
                  baseMediaDecodeTime: 0
                },
                id: +programMapTable.video,
                codec: "avc",
                type: "video"
              });
            }
            if (programMapTable.audio !== null) {
              event.tracks.push({
                timelineStartInfo: {
                  baseMediaDecodeTime: 0
                },
                id: +programMapTable.audio,
                codec: "adts",
                type: "audio"
              });
            }
            segmentHadPmt = true;
            self2.trigger("data", event);
          }
        })[data.type]();
      };
      this.reset = function() {
        video.size = 0;
        video.data.length = 0;
        audio.size = 0;
        audio.data.length = 0;
        this.trigger("reset");
      };
      this.flushStreams_ = function() {
        flushStream(video, "video");
        flushStream(audio, "audio");
        flushStream(timedMetadata, "timed-metadata");
      };
      this.flush = function() {
        if (!segmentHadPmt && programMapTable) {
          var pmt = {
            type: "metadata",
            tracks: []
          };
          if (programMapTable.video !== null) {
            pmt.tracks.push({
              timelineStartInfo: {
                baseMediaDecodeTime: 0
              },
              id: +programMapTable.video,
              codec: "avc",
              type: "video"
            });
          }
          if (programMapTable.audio !== null) {
            pmt.tracks.push({
              timelineStartInfo: {
                baseMediaDecodeTime: 0
              },
              id: +programMapTable.audio,
              codec: "adts",
              type: "audio"
            });
          }
          self2.trigger("data", pmt);
        }
        segmentHadPmt = false;
        this.flushStreams_();
        this.trigger("done");
      };
    };
    _ElementaryStream.prototype = new Stream();
    var m2ts = {
      PAT_PID: 0,
      MP2T_PACKET_LENGTH,
      TransportPacketStream: _TransportPacketStream,
      TransportParseStream: _TransportParseStream,
      ElementaryStream: _ElementaryStream,
      TimestampRolloverStream,
      CaptionStream: CaptionStream.CaptionStream,
      Cea608Stream: CaptionStream.Cea608Stream,
      Cea708Stream: CaptionStream.Cea708Stream,
      MetadataStream: require_metadata_stream()
    };
    for (type in StreamTypes) {
      if (StreamTypes.hasOwnProperty(type)) {
        m2ts[type] = StreamTypes[type];
      }
    }
    var type;
    module.exports = m2ts;
  }
});

// node_modules/mux.js/es/aac/utils.js
var require_utils = __commonJS({
  "node_modules/mux.js/es/aac/utils.js"(exports, module) {
    "use strict";
    var ADTS_SAMPLING_FREQUENCIES = [96e3, 88200, 64e3, 48e3, 44100, 32e3, 24e3, 22050, 16e3, 12e3, 11025, 8e3, 7350];
    var parseId3TagSize = function parseId3TagSize2(header, byteIndex) {
      var returnSize = header[byteIndex + 6] << 21 | header[byteIndex + 7] << 14 | header[byteIndex + 8] << 7 | header[byteIndex + 9], flags = header[byteIndex + 5], footerPresent = (flags & 16) >> 4;
      returnSize = returnSize >= 0 ? returnSize : 0;
      if (footerPresent) {
        return returnSize + 20;
      }
      return returnSize + 10;
    };
    var getId3Offset = function getId3Offset2(data, offset) {
      if (data.length - offset < 10 || data[offset] !== "I".charCodeAt(0) || data[offset + 1] !== "D".charCodeAt(0) || data[offset + 2] !== "3".charCodeAt(0)) {
        return offset;
      }
      offset += parseId3TagSize(data, offset);
      return getId3Offset2(data, offset);
    };
    var isLikelyAacData = function isLikelyAacData2(data) {
      var offset = getId3Offset(data, 0);
      return data.length >= offset + 2 && (data[offset] & 255) === 255 && (data[offset + 1] & 240) === 240 && // verify that the 2 layer bits are 0, aka this
      // is not mp3 data but aac data.
      (data[offset + 1] & 22) === 16;
    };
    var parseSyncSafeInteger = function parseSyncSafeInteger2(data) {
      return data[0] << 21 | data[1] << 14 | data[2] << 7 | data[3];
    };
    var percentEncode = function percentEncode2(bytes, start, end) {
      var i, result = "";
      for (i = start; i < end; i++) {
        result += "%" + ("00" + bytes[i].toString(16)).slice(-2);
      }
      return result;
    };
    var parseIso88591 = function parseIso885912(bytes, start, end) {
      return unescape(percentEncode(bytes, start, end));
    };
    var parseAdtsSize = function parseAdtsSize2(header, byteIndex) {
      var lowThree = (header[byteIndex + 5] & 224) >> 5, middle = header[byteIndex + 4] << 3, highTwo = header[byteIndex + 3] & 3 << 11;
      return highTwo | middle | lowThree;
    };
    var parseType = function parseType2(header, byteIndex) {
      if (header[byteIndex] === "I".charCodeAt(0) && header[byteIndex + 1] === "D".charCodeAt(0) && header[byteIndex + 2] === "3".charCodeAt(0)) {
        return "timed-metadata";
      } else if (header[byteIndex] & true && (header[byteIndex + 1] & 240) === 240) {
        return "audio";
      }
      return null;
    };
    var parseSampleRate = function parseSampleRate2(packet) {
      var i = 0;
      while (i + 5 < packet.length) {
        if (packet[i] !== 255 || (packet[i + 1] & 246) !== 240) {
          i++;
          continue;
        }
        return ADTS_SAMPLING_FREQUENCIES[(packet[i + 2] & 60) >>> 2];
      }
      return null;
    };
    var parseAacTimestamp = function parseAacTimestamp2(packet) {
      var frameStart, frameSize, frame, frameHeader;
      frameStart = 10;
      if (packet[5] & 64) {
        frameStart += 4;
        frameStart += parseSyncSafeInteger(packet.subarray(10, 14));
      }
      do {
        frameSize = parseSyncSafeInteger(packet.subarray(frameStart + 4, frameStart + 8));
        if (frameSize < 1) {
          return null;
        }
        frameHeader = String.fromCharCode(packet[frameStart], packet[frameStart + 1], packet[frameStart + 2], packet[frameStart + 3]);
        if (frameHeader === "PRIV") {
          frame = packet.subarray(frameStart + 10, frameStart + frameSize + 10);
          for (var i = 0; i < frame.byteLength; i++) {
            if (frame[i] === 0) {
              var owner = parseIso88591(frame, 0, i);
              if (owner === "com.apple.streaming.transportStreamTimestamp") {
                var d = frame.subarray(i + 1);
                var size = (d[3] & 1) << 30 | d[4] << 22 | d[5] << 14 | d[6] << 6 | d[7] >>> 2;
                size *= 4;
                size += d[7] & 3;
                return size;
              }
              break;
            }
          }
        }
        frameStart += 10;
        frameStart += frameSize;
      } while (frameStart < packet.byteLength);
      return null;
    };
    module.exports = {
      isLikelyAacData,
      parseId3TagSize,
      parseAdtsSize,
      parseType,
      parseSampleRate,
      parseAacTimestamp
    };
  }
});

// node_modules/mux.js/es/aac/index.js
var require_aac = __commonJS({
  "node_modules/mux.js/es/aac/index.js"(exports, module) {
    "use strict";
    var Stream = require_stream();
    var aacUtils = require_utils();
    var _AacStream;
    _AacStream = function AacStream() {
      var everything = new Uint8Array(), timeStamp = 0;
      _AacStream.prototype.init.call(this);
      this.setTimestamp = function(timestamp) {
        timeStamp = timestamp;
      };
      this.push = function(bytes) {
        var frameSize = 0, byteIndex = 0, bytesLeft, chunk, packet, tempLength;
        if (everything.length) {
          tempLength = everything.length;
          everything = new Uint8Array(bytes.byteLength + tempLength);
          everything.set(everything.subarray(0, tempLength));
          everything.set(bytes, tempLength);
        } else {
          everything = bytes;
        }
        while (everything.length - byteIndex >= 3) {
          if (everything[byteIndex] === "I".charCodeAt(0) && everything[byteIndex + 1] === "D".charCodeAt(0) && everything[byteIndex + 2] === "3".charCodeAt(0)) {
            if (everything.length - byteIndex < 10) {
              break;
            }
            frameSize = aacUtils.parseId3TagSize(everything, byteIndex);
            if (byteIndex + frameSize > everything.length) {
              break;
            }
            chunk = {
              type: "timed-metadata",
              data: everything.subarray(byteIndex, byteIndex + frameSize)
            };
            this.trigger("data", chunk);
            byteIndex += frameSize;
            continue;
          } else if ((everything[byteIndex] & 255) === 255 && (everything[byteIndex + 1] & 240) === 240) {
            if (everything.length - byteIndex < 7) {
              break;
            }
            frameSize = aacUtils.parseAdtsSize(everything, byteIndex);
            if (byteIndex + frameSize > everything.length) {
              break;
            }
            packet = {
              type: "audio",
              data: everything.subarray(byteIndex, byteIndex + frameSize),
              pts: timeStamp,
              dts: timeStamp
            };
            this.trigger("data", packet);
            byteIndex += frameSize;
            continue;
          }
          byteIndex++;
        }
        bytesLeft = everything.length - byteIndex;
        if (bytesLeft > 0) {
          everything = everything.subarray(byteIndex);
        } else {
          everything = new Uint8Array();
        }
      };
      this.reset = function() {
        everything = new Uint8Array();
        this.trigger("reset");
      };
      this.endTimeline = function() {
        everything = new Uint8Array();
        this.trigger("endedtimeline");
      };
    };
    _AacStream.prototype = new Stream();
    module.exports = _AacStream;
  }
});

// node_modules/mux.js/es/constants/audio-properties.js
var require_audio_properties = __commonJS({
  "node_modules/mux.js/es/constants/audio-properties.js"(exports, module) {
    var AUDIO_PROPERTIES = ["audioobjecttype", "channelcount", "samplerate", "samplingfrequencyindex", "samplesize"];
    module.exports = AUDIO_PROPERTIES;
  }
});

// node_modules/mux.js/es/constants/video-properties.js
var require_video_properties = __commonJS({
  "node_modules/mux.js/es/constants/video-properties.js"(exports, module) {
    var VIDEO_PROPERTIES = ["width", "height", "profileIdc", "levelIdc", "profileCompatibility", "sarRatio"];
    module.exports = VIDEO_PROPERTIES;
  }
});

// node_modules/mux.js/es/mp4/transmuxer.js
var require_transmuxer = __commonJS({
  "node_modules/mux.js/es/mp4/transmuxer.js"(exports, module) {
    "use strict";
    var Stream = require_stream();
    var mp4 = require_mp4_generator();
    var frameUtils = require_frame_utils();
    var audioFrameUtils = require_audio_frame_utils();
    var trackDecodeInfo = require_track_decode_info();
    var m2ts = require_m2ts();
    var clock = require_clock();
    var AdtsStream = require_adts();
    var H264Stream = require_h264().H264Stream;
    var AacStream = require_aac();
    var isLikelyAacData = require_utils().isLikelyAacData;
    var ONE_SECOND_IN_TS = require_clock().ONE_SECOND_IN_TS;
    var AUDIO_PROPERTIES = require_audio_properties();
    var VIDEO_PROPERTIES = require_video_properties();
    var _VideoSegmentStream;
    var _AudioSegmentStream;
    var _Transmuxer;
    var _CoalesceStream;
    var retriggerForStream = function retriggerForStream2(key, event) {
      event.stream = key;
      this.trigger("log", event);
    };
    var addPipelineLogRetriggers = function addPipelineLogRetriggers2(transmuxer2, pipeline) {
      var keys = Object.keys(pipeline);
      for (var i = 0; i < keys.length; i++) {
        var key = keys[i];
        if (key === "headOfPipeline" || !pipeline[key].on) {
          continue;
        }
        pipeline[key].on("log", retriggerForStream.bind(transmuxer2, key));
      }
    };
    var arrayEquals = function arrayEquals2(a, b) {
      var i;
      if (a.length !== b.length) {
        return false;
      }
      for (i = 0; i < a.length; i++) {
        if (a[i] !== b[i]) {
          return false;
        }
      }
      return true;
    };
    var generateSegmentTimingInfo = function generateSegmentTimingInfo2(baseMediaDecodeTime, startDts, startPts, endDts, endPts, prependedContentDuration) {
      var ptsOffsetFromDts = startPts - startDts, decodeDuration = endDts - startDts, presentationDuration = endPts - startPts;
      return {
        start: {
          dts: baseMediaDecodeTime,
          pts: baseMediaDecodeTime + ptsOffsetFromDts
        },
        end: {
          dts: baseMediaDecodeTime + decodeDuration,
          pts: baseMediaDecodeTime + presentationDuration
        },
        prependedContentDuration,
        baseMediaDecodeTime
      };
    };
    _AudioSegmentStream = function AudioSegmentStream(track, options) {
      var adtsFrames = [], sequenceNumber, earliestAllowedDts = 0, audioAppendStartTs = 0, videoBaseMediaDecodeTime = Infinity;
      options = options || {};
      sequenceNumber = options.firstSequenceNumber || 0;
      _AudioSegmentStream.prototype.init.call(this);
      this.push = function(data) {
        trackDecodeInfo.collectDtsInfo(track, data);
        if (track) {
          AUDIO_PROPERTIES.forEach(function(prop) {
            track[prop] = data[prop];
          });
        }
        adtsFrames.push(data);
      };
      this.setEarliestDts = function(earliestDts) {
        earliestAllowedDts = earliestDts;
      };
      this.setVideoBaseMediaDecodeTime = function(baseMediaDecodeTime) {
        videoBaseMediaDecodeTime = baseMediaDecodeTime;
      };
      this.setAudioAppendStart = function(timestamp) {
        audioAppendStartTs = timestamp;
      };
      this.flush = function() {
        var frames, moof, mdat, boxes, frameDuration, segmentDuration, videoClockCyclesOfSilencePrefixed;
        if (adtsFrames.length === 0) {
          this.trigger("done", "AudioSegmentStream");
          return;
        }
        frames = audioFrameUtils.trimAdtsFramesByEarliestDts(adtsFrames, track, earliestAllowedDts);
        track.baseMediaDecodeTime = trackDecodeInfo.calculateTrackBaseMediaDecodeTime(track, options.keepOriginalTimestamps);
        videoClockCyclesOfSilencePrefixed = audioFrameUtils.prefixWithSilence(track, frames, audioAppendStartTs, videoBaseMediaDecodeTime);
        track.samples = audioFrameUtils.generateSampleTable(frames);
        mdat = mp4.mdat(audioFrameUtils.concatenateFrameData(frames));
        adtsFrames = [];
        moof = mp4.moof(sequenceNumber, [track]);
        boxes = new Uint8Array(moof.byteLength + mdat.byteLength);
        sequenceNumber++;
        boxes.set(moof);
        boxes.set(mdat, moof.byteLength);
        trackDecodeInfo.clearDtsInfo(track);
        frameDuration = Math.ceil(ONE_SECOND_IN_TS * 1024 / track.samplerate);
        if (frames.length) {
          segmentDuration = frames.length * frameDuration;
          this.trigger("segmentTimingInfo", generateSegmentTimingInfo(
            // The audio track's baseMediaDecodeTime is in audio clock cycles, but the
            // frame info is in video clock cycles. Convert to match expectation of
            // listeners (that all timestamps will be based on video clock cycles).
            clock.audioTsToVideoTs(track.baseMediaDecodeTime, track.samplerate),
            // frame times are already in video clock, as is segment duration
            frames[0].dts,
            frames[0].pts,
            frames[0].dts + segmentDuration,
            frames[0].pts + segmentDuration,
            videoClockCyclesOfSilencePrefixed || 0
          ));
          this.trigger("timingInfo", {
            start: frames[0].pts,
            end: frames[0].pts + segmentDuration
          });
        }
        this.trigger("data", {
          track,
          boxes
        });
        this.trigger("done", "AudioSegmentStream");
      };
      this.reset = function() {
        trackDecodeInfo.clearDtsInfo(track);
        adtsFrames = [];
        this.trigger("reset");
      };
    };
    _AudioSegmentStream.prototype = new Stream();
    _VideoSegmentStream = function VideoSegmentStream(track, options) {
      var sequenceNumber, nalUnits = [], gopsToAlignWith = [], config, pps;
      options = options || {};
      sequenceNumber = options.firstSequenceNumber || 0;
      _VideoSegmentStream.prototype.init.call(this);
      delete track.minPTS;
      this.gopCache_ = [];
      this.push = function(nalUnit) {
        trackDecodeInfo.collectDtsInfo(track, nalUnit);
        if (nalUnit.nalUnitType === "seq_parameter_set_rbsp" && !config) {
          config = nalUnit.config;
          track.sps = [nalUnit.data];
          VIDEO_PROPERTIES.forEach(function(prop) {
            track[prop] = config[prop];
          }, this);
        }
        if (nalUnit.nalUnitType === "pic_parameter_set_rbsp" && !pps) {
          pps = nalUnit.data;
          track.pps = [nalUnit.data];
        }
        nalUnits.push(nalUnit);
      };
      this.flush = function() {
        var frames, gopForFusion, gops, moof, mdat, boxes, prependedContentDuration = 0, firstGop, lastGop;
        while (nalUnits.length) {
          if (nalUnits[0].nalUnitType === "access_unit_delimiter_rbsp") {
            break;
          }
          nalUnits.shift();
        }
        if (nalUnits.length === 0) {
          this.resetStream_();
          this.trigger("done", "VideoSegmentStream");
          return;
        }
        frames = frameUtils.groupNalsIntoFrames(nalUnits);
        gops = frameUtils.groupFramesIntoGops(frames);
        if (!gops[0][0].keyFrame) {
          gopForFusion = this.getGopForFusion_(nalUnits[0], track);
          if (gopForFusion) {
            prependedContentDuration = gopForFusion.duration;
            gops.unshift(gopForFusion);
            gops.byteLength += gopForFusion.byteLength;
            gops.nalCount += gopForFusion.nalCount;
            gops.pts = gopForFusion.pts;
            gops.dts = gopForFusion.dts;
            gops.duration += gopForFusion.duration;
          } else {
            gops = frameUtils.extendFirstKeyFrame(gops);
          }
        }
        if (gopsToAlignWith.length) {
          var alignedGops;
          if (options.alignGopsAtEnd) {
            alignedGops = this.alignGopsAtEnd_(gops);
          } else {
            alignedGops = this.alignGopsAtStart_(gops);
          }
          if (!alignedGops) {
            this.gopCache_.unshift({
              gop: gops.pop(),
              pps: track.pps,
              sps: track.sps
            });
            this.gopCache_.length = Math.min(6, this.gopCache_.length);
            nalUnits = [];
            this.resetStream_();
            this.trigger("done", "VideoSegmentStream");
            return;
          }
          trackDecodeInfo.clearDtsInfo(track);
          gops = alignedGops;
        }
        trackDecodeInfo.collectDtsInfo(track, gops);
        track.samples = frameUtils.generateSampleTable(gops);
        mdat = mp4.mdat(frameUtils.concatenateNalData(gops));
        track.baseMediaDecodeTime = trackDecodeInfo.calculateTrackBaseMediaDecodeTime(track, options.keepOriginalTimestamps);
        this.trigger("processedGopsInfo", gops.map(function(gop) {
          return {
            pts: gop.pts,
            dts: gop.dts,
            byteLength: gop.byteLength
          };
        }));
        firstGop = gops[0];
        lastGop = gops[gops.length - 1];
        this.trigger("segmentTimingInfo", generateSegmentTimingInfo(track.baseMediaDecodeTime, firstGop.dts, firstGop.pts, lastGop.dts + lastGop.duration, lastGop.pts + lastGop.duration, prependedContentDuration));
        this.trigger("timingInfo", {
          start: gops[0].pts,
          end: gops[gops.length - 1].pts + gops[gops.length - 1].duration
        });
        this.gopCache_.unshift({
          gop: gops.pop(),
          pps: track.pps,
          sps: track.sps
        });
        this.gopCache_.length = Math.min(6, this.gopCache_.length);
        nalUnits = [];
        this.trigger("baseMediaDecodeTime", track.baseMediaDecodeTime);
        this.trigger("timelineStartInfo", track.timelineStartInfo);
        moof = mp4.moof(sequenceNumber, [track]);
        boxes = new Uint8Array(moof.byteLength + mdat.byteLength);
        sequenceNumber++;
        boxes.set(moof);
        boxes.set(mdat, moof.byteLength);
        this.trigger("data", {
          track,
          boxes
        });
        this.resetStream_();
        this.trigger("done", "VideoSegmentStream");
      };
      this.reset = function() {
        this.resetStream_();
        nalUnits = [];
        this.gopCache_.length = 0;
        gopsToAlignWith.length = 0;
        this.trigger("reset");
      };
      this.resetStream_ = function() {
        trackDecodeInfo.clearDtsInfo(track);
        config = void 0;
        pps = void 0;
      };
      this.getGopForFusion_ = function(nalUnit) {
        var halfSecond = 45e3, allowableOverlap = 1e4, nearestDistance = Infinity, dtsDistance, nearestGopObj, currentGop, currentGopObj, i;
        for (i = 0; i < this.gopCache_.length; i++) {
          currentGopObj = this.gopCache_[i];
          currentGop = currentGopObj.gop;
          if (!(track.pps && arrayEquals(track.pps[0], currentGopObj.pps[0])) || !(track.sps && arrayEquals(track.sps[0], currentGopObj.sps[0]))) {
            continue;
          }
          if (currentGop.dts < track.timelineStartInfo.dts) {
            continue;
          }
          dtsDistance = nalUnit.dts - currentGop.dts - currentGop.duration;
          if (dtsDistance >= -allowableOverlap && dtsDistance <= halfSecond) {
            if (!nearestGopObj || nearestDistance > dtsDistance) {
              nearestGopObj = currentGopObj;
              nearestDistance = dtsDistance;
            }
          }
        }
        if (nearestGopObj) {
          return nearestGopObj.gop;
        }
        return null;
      };
      this.alignGopsAtStart_ = function(gops) {
        var alignIndex, gopIndex, align, gop, byteLength, nalCount, duration, alignedGops;
        byteLength = gops.byteLength;
        nalCount = gops.nalCount;
        duration = gops.duration;
        alignIndex = gopIndex = 0;
        while (alignIndex < gopsToAlignWith.length && gopIndex < gops.length) {
          align = gopsToAlignWith[alignIndex];
          gop = gops[gopIndex];
          if (align.pts === gop.pts) {
            break;
          }
          if (gop.pts > align.pts) {
            alignIndex++;
            continue;
          }
          gopIndex++;
          byteLength -= gop.byteLength;
          nalCount -= gop.nalCount;
          duration -= gop.duration;
        }
        if (gopIndex === 0) {
          return gops;
        }
        if (gopIndex === gops.length) {
          return null;
        }
        alignedGops = gops.slice(gopIndex);
        alignedGops.byteLength = byteLength;
        alignedGops.duration = duration;
        alignedGops.nalCount = nalCount;
        alignedGops.pts = alignedGops[0].pts;
        alignedGops.dts = alignedGops[0].dts;
        return alignedGops;
      };
      this.alignGopsAtEnd_ = function(gops) {
        var alignIndex, gopIndex, align, gop, alignEndIndex, matchFound;
        alignIndex = gopsToAlignWith.length - 1;
        gopIndex = gops.length - 1;
        alignEndIndex = null;
        matchFound = false;
        while (alignIndex >= 0 && gopIndex >= 0) {
          align = gopsToAlignWith[alignIndex];
          gop = gops[gopIndex];
          if (align.pts === gop.pts) {
            matchFound = true;
            break;
          }
          if (align.pts > gop.pts) {
            alignIndex--;
            continue;
          }
          if (alignIndex === gopsToAlignWith.length - 1) {
            alignEndIndex = gopIndex;
          }
          gopIndex--;
        }
        if (!matchFound && alignEndIndex === null) {
          return null;
        }
        var trimIndex;
        if (matchFound) {
          trimIndex = gopIndex;
        } else {
          trimIndex = alignEndIndex;
        }
        if (trimIndex === 0) {
          return gops;
        }
        var alignedGops = gops.slice(trimIndex);
        var metadata = alignedGops.reduce(function(total, gop2) {
          total.byteLength += gop2.byteLength;
          total.duration += gop2.duration;
          total.nalCount += gop2.nalCount;
          return total;
        }, {
          byteLength: 0,
          duration: 0,
          nalCount: 0
        });
        alignedGops.byteLength = metadata.byteLength;
        alignedGops.duration = metadata.duration;
        alignedGops.nalCount = metadata.nalCount;
        alignedGops.pts = alignedGops[0].pts;
        alignedGops.dts = alignedGops[0].dts;
        return alignedGops;
      };
      this.alignGopsWith = function(newGopsToAlignWith) {
        gopsToAlignWith = newGopsToAlignWith;
      };
    };
    _VideoSegmentStream.prototype = new Stream();
    _CoalesceStream = function CoalesceStream(options, metadataStream) {
      this.numberOfTracks = 0;
      this.metadataStream = metadataStream;
      options = options || {};
      if (typeof options.remux !== "undefined") {
        this.remuxTracks = !!options.remux;
      } else {
        this.remuxTracks = true;
      }
      if (typeof options.keepOriginalTimestamps === "boolean") {
        this.keepOriginalTimestamps = options.keepOriginalTimestamps;
      } else {
        this.keepOriginalTimestamps = false;
      }
      this.pendingTracks = [];
      this.videoTrack = null;
      this.pendingBoxes = [];
      this.pendingCaptions = [];
      this.pendingMetadata = [];
      this.pendingBytes = 0;
      this.emittedTracks = 0;
      _CoalesceStream.prototype.init.call(this);
      this.push = function(output) {
        if (output.content || output.text) {
          return this.pendingCaptions.push(output);
        }
        if (output.frames) {
          return this.pendingMetadata.push(output);
        }
        this.pendingTracks.push(output.track);
        this.pendingBytes += output.boxes.byteLength;
        if (output.track.type === "video") {
          this.videoTrack = output.track;
          this.pendingBoxes.push(output.boxes);
        }
        if (output.track.type === "audio") {
          this.audioTrack = output.track;
          this.pendingBoxes.unshift(output.boxes);
        }
      };
    };
    _CoalesceStream.prototype = new Stream();
    _CoalesceStream.prototype.flush = function(flushSource) {
      var offset = 0, event = {
        captions: [],
        captionStreams: {},
        metadata: [],
        info: {}
      }, caption, id3, initSegment, timelineStartPts = 0, i;
      if (this.pendingTracks.length < this.numberOfTracks) {
        if (flushSource !== "VideoSegmentStream" && flushSource !== "AudioSegmentStream") {
          return;
        } else if (this.remuxTracks) {
          return;
        } else if (this.pendingTracks.length === 0) {
          this.emittedTracks++;
          if (this.emittedTracks >= this.numberOfTracks) {
            this.trigger("done");
            this.emittedTracks = 0;
          }
          return;
        }
      }
      if (this.videoTrack) {
        timelineStartPts = this.videoTrack.timelineStartInfo.pts;
        VIDEO_PROPERTIES.forEach(function(prop) {
          event.info[prop] = this.videoTrack[prop];
        }, this);
      } else if (this.audioTrack) {
        timelineStartPts = this.audioTrack.timelineStartInfo.pts;
        AUDIO_PROPERTIES.forEach(function(prop) {
          event.info[prop] = this.audioTrack[prop];
        }, this);
      }
      if (this.videoTrack || this.audioTrack) {
        if (this.pendingTracks.length === 1) {
          event.type = this.pendingTracks[0].type;
        } else {
          event.type = "combined";
        }
        this.emittedTracks += this.pendingTracks.length;
        initSegment = mp4.initSegment(this.pendingTracks);
        event.initSegment = new Uint8Array(initSegment.byteLength);
        event.initSegment.set(initSegment);
        event.data = new Uint8Array(this.pendingBytes);
        for (i = 0; i < this.pendingBoxes.length; i++) {
          event.data.set(this.pendingBoxes[i], offset);
          offset += this.pendingBoxes[i].byteLength;
        }
        for (i = 0; i < this.pendingCaptions.length; i++) {
          caption = this.pendingCaptions[i];
          caption.startTime = clock.metadataTsToSeconds(caption.startPts, timelineStartPts, this.keepOriginalTimestamps);
          caption.endTime = clock.metadataTsToSeconds(caption.endPts, timelineStartPts, this.keepOriginalTimestamps);
          event.captionStreams[caption.stream] = true;
          event.captions.push(caption);
        }
        for (i = 0; i < this.pendingMetadata.length; i++) {
          id3 = this.pendingMetadata[i];
          id3.cueTime = clock.metadataTsToSeconds(id3.pts, timelineStartPts, this.keepOriginalTimestamps);
          event.metadata.push(id3);
        }
        event.metadata.dispatchType = this.metadataStream.dispatchType;
        this.pendingTracks.length = 0;
        this.videoTrack = null;
        this.pendingBoxes.length = 0;
        this.pendingCaptions.length = 0;
        this.pendingBytes = 0;
        this.pendingMetadata.length = 0;
        this.trigger("data", event);
        for (i = 0; i < event.captions.length; i++) {
          caption = event.captions[i];
          this.trigger("caption", caption);
        }
        for (i = 0; i < event.metadata.length; i++) {
          id3 = event.metadata[i];
          this.trigger("id3Frame", id3);
        }
      }
      if (this.emittedTracks >= this.numberOfTracks) {
        this.trigger("done");
        this.emittedTracks = 0;
      }
    };
    _CoalesceStream.prototype.setRemux = function(val) {
      this.remuxTracks = val;
    };
    _Transmuxer = function Transmuxer(options) {
      var self2 = this, hasFlushed = true, videoTrack, audioTrack;
      _Transmuxer.prototype.init.call(this);
      options = options || {};
      this.baseMediaDecodeTime = options.baseMediaDecodeTime || 0;
      this.transmuxPipeline_ = {};
      this.setupAacPipeline = function() {
        var pipeline = {};
        this.transmuxPipeline_ = pipeline;
        pipeline.type = "aac";
        pipeline.metadataStream = new m2ts.MetadataStream();
        pipeline.aacStream = new AacStream();
        pipeline.audioTimestampRolloverStream = new m2ts.TimestampRolloverStream("audio");
        pipeline.timedMetadataTimestampRolloverStream = new m2ts.TimestampRolloverStream("timed-metadata");
        pipeline.adtsStream = new AdtsStream();
        pipeline.coalesceStream = new _CoalesceStream(options, pipeline.metadataStream);
        pipeline.headOfPipeline = pipeline.aacStream;
        pipeline.aacStream.pipe(pipeline.audioTimestampRolloverStream).pipe(pipeline.adtsStream);
        pipeline.aacStream.pipe(pipeline.timedMetadataTimestampRolloverStream).pipe(pipeline.metadataStream).pipe(pipeline.coalesceStream);
        pipeline.metadataStream.on("timestamp", function(frame) {
          pipeline.aacStream.setTimestamp(frame.timeStamp);
        });
        pipeline.aacStream.on("data", function(data) {
          if (data.type !== "timed-metadata" && data.type !== "audio" || pipeline.audioSegmentStream) {
            return;
          }
          audioTrack = audioTrack || {
            timelineStartInfo: {
              baseMediaDecodeTime: self2.baseMediaDecodeTime
            },
            codec: "adts",
            type: "audio"
          };
          pipeline.coalesceStream.numberOfTracks++;
          pipeline.audioSegmentStream = new _AudioSegmentStream(audioTrack, options);
          pipeline.audioSegmentStream.on("log", self2.getLogTrigger_("audioSegmentStream"));
          pipeline.audioSegmentStream.on("timingInfo", self2.trigger.bind(self2, "audioTimingInfo"));
          pipeline.adtsStream.pipe(pipeline.audioSegmentStream).pipe(pipeline.coalesceStream);
          self2.trigger("trackinfo", {
            hasAudio: !!audioTrack,
            hasVideo: !!videoTrack
          });
        });
        pipeline.coalesceStream.on("data", this.trigger.bind(this, "data"));
        pipeline.coalesceStream.on("done", this.trigger.bind(this, "done"));
        addPipelineLogRetriggers(this, pipeline);
      };
      this.setupTsPipeline = function() {
        var pipeline = {};
        this.transmuxPipeline_ = pipeline;
        pipeline.type = "ts";
        pipeline.metadataStream = new m2ts.MetadataStream();
        pipeline.packetStream = new m2ts.TransportPacketStream();
        pipeline.parseStream = new m2ts.TransportParseStream();
        pipeline.elementaryStream = new m2ts.ElementaryStream();
        pipeline.timestampRolloverStream = new m2ts.TimestampRolloverStream();
        pipeline.adtsStream = new AdtsStream();
        pipeline.h264Stream = new H264Stream();
        pipeline.captionStream = new m2ts.CaptionStream(options);
        pipeline.coalesceStream = new _CoalesceStream(options, pipeline.metadataStream);
        pipeline.headOfPipeline = pipeline.packetStream;
        pipeline.packetStream.pipe(pipeline.parseStream).pipe(pipeline.elementaryStream).pipe(pipeline.timestampRolloverStream);
        pipeline.timestampRolloverStream.pipe(pipeline.h264Stream);
        pipeline.timestampRolloverStream.pipe(pipeline.adtsStream);
        pipeline.timestampRolloverStream.pipe(pipeline.metadataStream).pipe(pipeline.coalesceStream);
        pipeline.h264Stream.pipe(pipeline.captionStream).pipe(pipeline.coalesceStream);
        pipeline.elementaryStream.on("data", function(data) {
          var i;
          if (data.type === "metadata") {
            i = data.tracks.length;
            while (i--) {
              if (!videoTrack && data.tracks[i].type === "video") {
                videoTrack = data.tracks[i];
                videoTrack.timelineStartInfo.baseMediaDecodeTime = self2.baseMediaDecodeTime;
              } else if (!audioTrack && data.tracks[i].type === "audio") {
                audioTrack = data.tracks[i];
                audioTrack.timelineStartInfo.baseMediaDecodeTime = self2.baseMediaDecodeTime;
              }
            }
            if (videoTrack && !pipeline.videoSegmentStream) {
              pipeline.coalesceStream.numberOfTracks++;
              pipeline.videoSegmentStream = new _VideoSegmentStream(videoTrack, options);
              pipeline.videoSegmentStream.on("log", self2.getLogTrigger_("videoSegmentStream"));
              pipeline.videoSegmentStream.on("timelineStartInfo", function(timelineStartInfo) {
                if (audioTrack && !options.keepOriginalTimestamps) {
                  audioTrack.timelineStartInfo = timelineStartInfo;
                  pipeline.audioSegmentStream.setEarliestDts(timelineStartInfo.dts - self2.baseMediaDecodeTime);
                }
              });
              pipeline.videoSegmentStream.on("processedGopsInfo", self2.trigger.bind(self2, "gopInfo"));
              pipeline.videoSegmentStream.on("segmentTimingInfo", self2.trigger.bind(self2, "videoSegmentTimingInfo"));
              pipeline.videoSegmentStream.on("baseMediaDecodeTime", function(baseMediaDecodeTime) {
                if (audioTrack) {
                  pipeline.audioSegmentStream.setVideoBaseMediaDecodeTime(baseMediaDecodeTime);
                }
              });
              pipeline.videoSegmentStream.on("timingInfo", self2.trigger.bind(self2, "videoTimingInfo"));
              pipeline.h264Stream.pipe(pipeline.videoSegmentStream).pipe(pipeline.coalesceStream);
            }
            if (audioTrack && !pipeline.audioSegmentStream) {
              pipeline.coalesceStream.numberOfTracks++;
              pipeline.audioSegmentStream = new _AudioSegmentStream(audioTrack, options);
              pipeline.audioSegmentStream.on("log", self2.getLogTrigger_("audioSegmentStream"));
              pipeline.audioSegmentStream.on("timingInfo", self2.trigger.bind(self2, "audioTimingInfo"));
              pipeline.audioSegmentStream.on("segmentTimingInfo", self2.trigger.bind(self2, "audioSegmentTimingInfo"));
              pipeline.adtsStream.pipe(pipeline.audioSegmentStream).pipe(pipeline.coalesceStream);
            }
            self2.trigger("trackinfo", {
              hasAudio: !!audioTrack,
              hasVideo: !!videoTrack
            });
          }
        });
        pipeline.coalesceStream.on("data", this.trigger.bind(this, "data"));
        pipeline.coalesceStream.on("id3Frame", function(id3Frame) {
          id3Frame.dispatchType = pipeline.metadataStream.dispatchType;
          self2.trigger("id3Frame", id3Frame);
        });
        pipeline.coalesceStream.on("caption", this.trigger.bind(this, "caption"));
        pipeline.coalesceStream.on("done", this.trigger.bind(this, "done"));
        addPipelineLogRetriggers(this, pipeline);
      };
      this.setBaseMediaDecodeTime = function(baseMediaDecodeTime) {
        var pipeline = this.transmuxPipeline_;
        if (!options.keepOriginalTimestamps) {
          this.baseMediaDecodeTime = baseMediaDecodeTime;
        }
        if (audioTrack) {
          audioTrack.timelineStartInfo.dts = void 0;
          audioTrack.timelineStartInfo.pts = void 0;
          trackDecodeInfo.clearDtsInfo(audioTrack);
          if (pipeline.audioTimestampRolloverStream) {
            pipeline.audioTimestampRolloverStream.discontinuity();
          }
        }
        if (videoTrack) {
          if (pipeline.videoSegmentStream) {
            pipeline.videoSegmentStream.gopCache_ = [];
          }
          videoTrack.timelineStartInfo.dts = void 0;
          videoTrack.timelineStartInfo.pts = void 0;
          trackDecodeInfo.clearDtsInfo(videoTrack);
          pipeline.captionStream.reset();
        }
        if (pipeline.timestampRolloverStream) {
          pipeline.timestampRolloverStream.discontinuity();
        }
      };
      this.setAudioAppendStart = function(timestamp) {
        if (audioTrack) {
          this.transmuxPipeline_.audioSegmentStream.setAudioAppendStart(timestamp);
        }
      };
      this.setRemux = function(val) {
        var pipeline = this.transmuxPipeline_;
        options.remux = val;
        if (pipeline && pipeline.coalesceStream) {
          pipeline.coalesceStream.setRemux(val);
        }
      };
      this.alignGopsWith = function(gopsToAlignWith) {
        if (videoTrack && this.transmuxPipeline_.videoSegmentStream) {
          this.transmuxPipeline_.videoSegmentStream.alignGopsWith(gopsToAlignWith);
        }
      };
      this.getLogTrigger_ = function(key) {
        var self3 = this;
        return function(event) {
          event.stream = key;
          self3.trigger("log", event);
        };
      };
      this.push = function(data) {
        if (hasFlushed) {
          var isAac = isLikelyAacData(data);
          if (isAac && this.transmuxPipeline_.type !== "aac") {
            this.setupAacPipeline();
          } else if (!isAac && this.transmuxPipeline_.type !== "ts") {
            this.setupTsPipeline();
          }
          hasFlushed = false;
        }
        this.transmuxPipeline_.headOfPipeline.push(data);
      };
      this.flush = function() {
        hasFlushed = true;
        this.transmuxPipeline_.headOfPipeline.flush();
      };
      this.endTimeline = function() {
        this.transmuxPipeline_.headOfPipeline.endTimeline();
      };
      this.reset = function() {
        if (this.transmuxPipeline_.headOfPipeline) {
          this.transmuxPipeline_.headOfPipeline.reset();
        }
      };
      this.resetCaptions = function() {
        if (this.transmuxPipeline_.captionStream) {
          this.transmuxPipeline_.captionStream.reset();
        }
      };
    };
    _Transmuxer.prototype = new Stream();
    module.exports = {
      Transmuxer: _Transmuxer,
      VideoSegmentStream: _VideoSegmentStream,
      AudioSegmentStream: _AudioSegmentStream,
      AUDIO_PROPERTIES,
      VIDEO_PROPERTIES,
      // exported for testing
      generateSegmentTimingInfo
    };
  }
});

// node_modules/mux.js/es/tools/parse-sidx.js
var require_parse_sidx = __commonJS({
  "node_modules/mux.js/es/tools/parse-sidx.js"(exports, module) {
    var getUint64 = require_numbers().getUint64;
    var parseSidx = function parseSidx2(data) {
      var view = new DataView(data.buffer, data.byteOffset, data.byteLength), result = {
        version: data[0],
        flags: new Uint8Array(data.subarray(1, 4)),
        references: [],
        referenceId: view.getUint32(4),
        timescale: view.getUint32(8)
      }, i = 12;
      if (result.version === 0) {
        result.earliestPresentationTime = view.getUint32(i);
        result.firstOffset = view.getUint32(i + 4);
        i += 8;
      } else {
        result.earliestPresentationTime = getUint64(data.subarray(i));
        result.firstOffset = getUint64(data.subarray(i + 8));
        i += 16;
      }
      i += 2;
      var referenceCount = view.getUint16(i);
      i += 2;
      for (; referenceCount > 0; i += 12, referenceCount--) {
        result.references.push({
          referenceType: (data[i] & 128) >>> 7,
          referencedSize: view.getUint32(i) & 2147483647,
          subsegmentDuration: view.getUint32(i + 4),
          startsWithSap: !!(data[i + 8] & 128),
          sapType: (data[i + 8] & 112) >>> 4,
          sapDeltaTime: view.getUint32(i + 8) & 268435455
        });
      }
      return result;
    };
    module.exports = parseSidx;
  }
});

// node_modules/mux.js/es/tools/mp4-inspector.js
var require_mp4_inspector = __commonJS({
  "node_modules/mux.js/es/tools/mp4-inspector.js"(exports, module) {
    "use strict";
    var numberHelpers = require_numbers();
    var MAX_UINT32 = numberHelpers.MAX_UINT32;
    var getUint64 = numberHelpers.getUint64;
    var inspectMp4;
    var _textifyMp;
    var parseMp4Date = function parseMp4Date2(seconds) {
      return new Date(seconds * 1e3 - 20828448e5);
    };
    var parseType = require_parse_type();
    var findBox = require_find_box();
    var nalParse = function nalParse2(avcStream) {
      var avcView = new DataView(avcStream.buffer, avcStream.byteOffset, avcStream.byteLength), result = [], i, length;
      for (i = 0; i + 4 < avcStream.length; i += length) {
        length = avcView.getUint32(i);
        i += 4;
        if (length <= 0) {
          result.push("<span style='color:red;'>MALFORMED DATA</span>");
          continue;
        }
        switch (avcStream[i] & 31) {
          case 1:
            result.push("slice_layer_without_partitioning_rbsp");
            break;
          case 5:
            result.push("slice_layer_without_partitioning_rbsp_idr");
            break;
          case 6:
            result.push("sei_rbsp");
            break;
          case 7:
            result.push("seq_parameter_set_rbsp");
            break;
          case 8:
            result.push("pic_parameter_set_rbsp");
            break;
          case 9:
            result.push("access_unit_delimiter_rbsp");
            break;
          default:
            result.push("UNKNOWN NAL - " + avcStream[i] & 31);
            break;
        }
      }
      return result;
    };
    var parse = {
      // codingname, not a first-class box type. stsd entries share the
      // same format as real boxes so the parsing infrastructure can be
      // shared
      avc1: function avc1(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength);
        return {
          dataReferenceIndex: view.getUint16(6),
          width: view.getUint16(24),
          height: view.getUint16(26),
          horizresolution: view.getUint16(28) + view.getUint16(30) / 16,
          vertresolution: view.getUint16(32) + view.getUint16(34) / 16,
          frameCount: view.getUint16(40),
          depth: view.getUint16(74),
          config: inspectMp4(data.subarray(78, data.byteLength))
        };
      },
      avcC: function avcC(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength), result = {
          configurationVersion: data[0],
          avcProfileIndication: data[1],
          profileCompatibility: data[2],
          avcLevelIndication: data[3],
          lengthSizeMinusOne: data[4] & 3,
          sps: [],
          pps: []
        }, numOfSequenceParameterSets = data[5] & 31, numOfPictureParameterSets, nalSize, offset, i;
        offset = 6;
        for (i = 0; i < numOfSequenceParameterSets; i++) {
          nalSize = view.getUint16(offset);
          offset += 2;
          result.sps.push(new Uint8Array(data.subarray(offset, offset + nalSize)));
          offset += nalSize;
        }
        numOfPictureParameterSets = data[offset];
        offset++;
        for (i = 0; i < numOfPictureParameterSets; i++) {
          nalSize = view.getUint16(offset);
          offset += 2;
          result.pps.push(new Uint8Array(data.subarray(offset, offset + nalSize)));
          offset += nalSize;
        }
        return result;
      },
      btrt: function btrt(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength);
        return {
          bufferSizeDB: view.getUint32(0),
          maxBitrate: view.getUint32(4),
          avgBitrate: view.getUint32(8)
        };
      },
      edts: function edts(data) {
        return {
          boxes: inspectMp4(data)
        };
      },
      elst: function elst(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength), result = {
          version: view.getUint8(0),
          flags: new Uint8Array(data.subarray(1, 4)),
          edits: []
        }, entryCount = view.getUint32(4), i;
        for (i = 8; entryCount; entryCount--) {
          if (result.version === 0) {
            result.edits.push({
              segmentDuration: view.getUint32(i),
              mediaTime: view.getInt32(i + 4),
              mediaRate: view.getUint16(i + 8) + view.getUint16(i + 10) / (256 * 256)
            });
            i += 12;
          } else {
            result.edits.push({
              segmentDuration: getUint64(data.subarray(i)),
              mediaTime: getUint64(data.subarray(i + 8)),
              mediaRate: view.getUint16(i + 16) + view.getUint16(i + 18) / (256 * 256)
            });
            i += 20;
          }
        }
        return result;
      },
      esds: function esds(data) {
        return {
          version: data[0],
          flags: new Uint8Array(data.subarray(1, 4)),
          esId: data[6] << 8 | data[7],
          streamPriority: data[8] & 31,
          decoderConfig: {
            objectProfileIndication: data[11],
            streamType: data[12] >>> 2 & 63,
            bufferSize: data[13] << 16 | data[14] << 8 | data[15],
            maxBitrate: data[16] << 24 | data[17] << 16 | data[18] << 8 | data[19],
            avgBitrate: data[20] << 24 | data[21] << 16 | data[22] << 8 | data[23],
            decoderConfigDescriptor: {
              tag: data[24],
              length: data[25],
              audioObjectType: data[26] >>> 3 & 31,
              samplingFrequencyIndex: (data[26] & 7) << 1 | data[27] >>> 7 & 1,
              channelConfiguration: data[27] >>> 3 & 15
            }
          }
        };
      },
      ftyp: function ftyp(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength), result = {
          majorBrand: parseType(data.subarray(0, 4)),
          minorVersion: view.getUint32(4),
          compatibleBrands: []
        }, i = 8;
        while (i < data.byteLength) {
          result.compatibleBrands.push(parseType(data.subarray(i, i + 4)));
          i += 4;
        }
        return result;
      },
      dinf: function dinf(data) {
        return {
          boxes: inspectMp4(data)
        };
      },
      dref: function dref(data) {
        return {
          version: data[0],
          flags: new Uint8Array(data.subarray(1, 4)),
          dataReferences: inspectMp4(data.subarray(8))
        };
      },
      hdlr: function hdlr(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength), result = {
          version: view.getUint8(0),
          flags: new Uint8Array(data.subarray(1, 4)),
          handlerType: parseType(data.subarray(8, 12)),
          name: ""
        }, i = 8;
        for (i = 24; i < data.byteLength; i++) {
          if (data[i] === 0) {
            i++;
            break;
          }
          result.name += String.fromCharCode(data[i]);
        }
        result.name = decodeURIComponent(escape(result.name));
        return result;
      },
      mdat: function mdat(data) {
        return {
          byteLength: data.byteLength,
          nals: nalParse(data)
        };
      },
      mdhd: function mdhd(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength), i = 4, language, result = {
          version: view.getUint8(0),
          flags: new Uint8Array(data.subarray(1, 4)),
          language: ""
        };
        if (result.version === 1) {
          i += 4;
          result.creationTime = parseMp4Date(view.getUint32(i));
          i += 8;
          result.modificationTime = parseMp4Date(view.getUint32(i));
          i += 4;
          result.timescale = view.getUint32(i);
          i += 8;
          result.duration = view.getUint32(i);
        } else {
          result.creationTime = parseMp4Date(view.getUint32(i));
          i += 4;
          result.modificationTime = parseMp4Date(view.getUint32(i));
          i += 4;
          result.timescale = view.getUint32(i);
          i += 4;
          result.duration = view.getUint32(i);
        }
        i += 4;
        language = view.getUint16(i);
        result.language += String.fromCharCode((language >> 10) + 96);
        result.language += String.fromCharCode(((language & 992) >> 5) + 96);
        result.language += String.fromCharCode((language & 31) + 96);
        return result;
      },
      mdia: function mdia(data) {
        return {
          boxes: inspectMp4(data)
        };
      },
      mfhd: function mfhd(data) {
        return {
          version: data[0],
          flags: new Uint8Array(data.subarray(1, 4)),
          sequenceNumber: data[4] << 24 | data[5] << 16 | data[6] << 8 | data[7]
        };
      },
      minf: function minf(data) {
        return {
          boxes: inspectMp4(data)
        };
      },
      // codingname, not a first-class box type. stsd entries share the
      // same format as real boxes so the parsing infrastructure can be
      // shared
      mp4a: function mp4a(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength), result = {
          // 6 bytes reserved
          dataReferenceIndex: view.getUint16(6),
          // 4 + 4 bytes reserved
          channelcount: view.getUint16(16),
          samplesize: view.getUint16(18),
          // 2 bytes pre_defined
          // 2 bytes reserved
          samplerate: view.getUint16(24) + view.getUint16(26) / 65536
        };
        if (data.byteLength > 28) {
          result.streamDescriptor = inspectMp4(data.subarray(28))[0];
        }
        return result;
      },
      moof: function moof(data) {
        return {
          boxes: inspectMp4(data)
        };
      },
      moov: function moov(data) {
        return {
          boxes: inspectMp4(data)
        };
      },
      mvex: function mvex(data) {
        return {
          boxes: inspectMp4(data)
        };
      },
      mvhd: function mvhd(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength), i = 4, result = {
          version: view.getUint8(0),
          flags: new Uint8Array(data.subarray(1, 4))
        };
        if (result.version === 1) {
          i += 4;
          result.creationTime = parseMp4Date(view.getUint32(i));
          i += 8;
          result.modificationTime = parseMp4Date(view.getUint32(i));
          i += 4;
          result.timescale = view.getUint32(i);
          i += 8;
          result.duration = view.getUint32(i);
        } else {
          result.creationTime = parseMp4Date(view.getUint32(i));
          i += 4;
          result.modificationTime = parseMp4Date(view.getUint32(i));
          i += 4;
          result.timescale = view.getUint32(i);
          i += 4;
          result.duration = view.getUint32(i);
        }
        i += 4;
        result.rate = view.getUint16(i) + view.getUint16(i + 2) / 16;
        i += 4;
        result.volume = view.getUint8(i) + view.getUint8(i + 1) / 8;
        i += 2;
        i += 2;
        i += 2 * 4;
        result.matrix = new Uint32Array(data.subarray(i, i + 9 * 4));
        i += 9 * 4;
        i += 6 * 4;
        result.nextTrackId = view.getUint32(i);
        return result;
      },
      pdin: function pdin(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength);
        return {
          version: view.getUint8(0),
          flags: new Uint8Array(data.subarray(1, 4)),
          rate: view.getUint32(4),
          initialDelay: view.getUint32(8)
        };
      },
      sdtp: function sdtp(data) {
        var result = {
          version: data[0],
          flags: new Uint8Array(data.subarray(1, 4)),
          samples: []
        }, i;
        for (i = 4; i < data.byteLength; i++) {
          result.samples.push({
            dependsOn: (data[i] & 48) >> 4,
            isDependedOn: (data[i] & 12) >> 2,
            hasRedundancy: data[i] & 3
          });
        }
        return result;
      },
      sidx: require_parse_sidx(),
      smhd: function smhd(data) {
        return {
          version: data[0],
          flags: new Uint8Array(data.subarray(1, 4)),
          balance: data[4] + data[5] / 256
        };
      },
      stbl: function stbl(data) {
        return {
          boxes: inspectMp4(data)
        };
      },
      ctts: function ctts(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength), result = {
          version: view.getUint8(0),
          flags: new Uint8Array(data.subarray(1, 4)),
          compositionOffsets: []
        }, entryCount = view.getUint32(4), i;
        for (i = 8; entryCount; i += 8, entryCount--) {
          result.compositionOffsets.push({
            sampleCount: view.getUint32(i),
            sampleOffset: view[result.version === 0 ? "getUint32" : "getInt32"](i + 4)
          });
        }
        return result;
      },
      stss: function stss(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength), result = {
          version: view.getUint8(0),
          flags: new Uint8Array(data.subarray(1, 4)),
          syncSamples: []
        }, entryCount = view.getUint32(4), i;
        for (i = 8; entryCount; i += 4, entryCount--) {
          result.syncSamples.push(view.getUint32(i));
        }
        return result;
      },
      stco: function stco(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength), result = {
          version: data[0],
          flags: new Uint8Array(data.subarray(1, 4)),
          chunkOffsets: []
        }, entryCount = view.getUint32(4), i;
        for (i = 8; entryCount; i += 4, entryCount--) {
          result.chunkOffsets.push(view.getUint32(i));
        }
        return result;
      },
      stsc: function stsc(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength), entryCount = view.getUint32(4), result = {
          version: data[0],
          flags: new Uint8Array(data.subarray(1, 4)),
          sampleToChunks: []
        }, i;
        for (i = 8; entryCount; i += 12, entryCount--) {
          result.sampleToChunks.push({
            firstChunk: view.getUint32(i),
            samplesPerChunk: view.getUint32(i + 4),
            sampleDescriptionIndex: view.getUint32(i + 8)
          });
        }
        return result;
      },
      stsd: function stsd(data) {
        return {
          version: data[0],
          flags: new Uint8Array(data.subarray(1, 4)),
          sampleDescriptions: inspectMp4(data.subarray(8))
        };
      },
      stsz: function stsz(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength), result = {
          version: data[0],
          flags: new Uint8Array(data.subarray(1, 4)),
          sampleSize: view.getUint32(4),
          entries: []
        }, i;
        for (i = 12; i < data.byteLength; i += 4) {
          result.entries.push(view.getUint32(i));
        }
        return result;
      },
      stts: function stts(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength), result = {
          version: data[0],
          flags: new Uint8Array(data.subarray(1, 4)),
          timeToSamples: []
        }, entryCount = view.getUint32(4), i;
        for (i = 8; entryCount; i += 8, entryCount--) {
          result.timeToSamples.push({
            sampleCount: view.getUint32(i),
            sampleDelta: view.getUint32(i + 4)
          });
        }
        return result;
      },
      styp: function styp(data) {
        return parse.ftyp(data);
      },
      tfdt: require_parse_tfdt(),
      tfhd: require_parse_tfhd(),
      tkhd: function tkhd(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength), i = 4, result = {
          version: view.getUint8(0),
          flags: new Uint8Array(data.subarray(1, 4))
        };
        if (result.version === 1) {
          i += 4;
          result.creationTime = parseMp4Date(view.getUint32(i));
          i += 8;
          result.modificationTime = parseMp4Date(view.getUint32(i));
          i += 4;
          result.trackId = view.getUint32(i);
          i += 4;
          i += 8;
          result.duration = view.getUint32(i);
        } else {
          result.creationTime = parseMp4Date(view.getUint32(i));
          i += 4;
          result.modificationTime = parseMp4Date(view.getUint32(i));
          i += 4;
          result.trackId = view.getUint32(i);
          i += 4;
          i += 4;
          result.duration = view.getUint32(i);
        }
        i += 4;
        i += 2 * 4;
        result.layer = view.getUint16(i);
        i += 2;
        result.alternateGroup = view.getUint16(i);
        i += 2;
        result.volume = view.getUint8(i) + view.getUint8(i + 1) / 8;
        i += 2;
        i += 2;
        result.matrix = new Uint32Array(data.subarray(i, i + 9 * 4));
        i += 9 * 4;
        result.width = view.getUint16(i) + view.getUint16(i + 2) / 65536;
        i += 4;
        result.height = view.getUint16(i) + view.getUint16(i + 2) / 65536;
        return result;
      },
      traf: function traf(data) {
        return {
          boxes: inspectMp4(data)
        };
      },
      trak: function trak(data) {
        return {
          boxes: inspectMp4(data)
        };
      },
      trex: function trex(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength);
        return {
          version: data[0],
          flags: new Uint8Array(data.subarray(1, 4)),
          trackId: view.getUint32(4),
          defaultSampleDescriptionIndex: view.getUint32(8),
          defaultSampleDuration: view.getUint32(12),
          defaultSampleSize: view.getUint32(16),
          sampleDependsOn: data[20] & 3,
          sampleIsDependedOn: (data[21] & 192) >> 6,
          sampleHasRedundancy: (data[21] & 48) >> 4,
          samplePaddingValue: (data[21] & 14) >> 1,
          sampleIsDifferenceSample: !!(data[21] & 1),
          sampleDegradationPriority: view.getUint16(22)
        };
      },
      trun: require_parse_trun(),
      "url ": function url(data) {
        return {
          version: data[0],
          flags: new Uint8Array(data.subarray(1, 4))
        };
      },
      vmhd: function vmhd(data) {
        var view = new DataView(data.buffer, data.byteOffset, data.byteLength);
        return {
          version: data[0],
          flags: new Uint8Array(data.subarray(1, 4)),
          graphicsmode: view.getUint16(4),
          opcolor: new Uint16Array([view.getUint16(6), view.getUint16(8), view.getUint16(10)])
        };
      }
    };
    inspectMp4 = function inspectMp42(data) {
      var i = 0, result = [], view, size, type, end, box;
      var ab = new ArrayBuffer(data.length);
      var v = new Uint8Array(ab);
      for (var z = 0; z < data.length; ++z) {
        v[z] = data[z];
      }
      view = new DataView(ab);
      while (i < data.byteLength) {
        size = view.getUint32(i);
        type = parseType(data.subarray(i + 4, i + 8));
        end = size > 1 ? i + size : data.byteLength;
        box = (parse[type] || function(data2) {
          return {
            data: data2
          };
        })(data.subarray(i + 8, end));
        box.size = size;
        box.type = type;
        result.push(box);
        i = end;
      }
      return result;
    };
    _textifyMp = function textifyMp4(inspectedMp4, depth) {
      var indent;
      depth = depth || 0;
      indent = new Array(depth * 2 + 1).join(" ");
      return inspectedMp4.map(function(box, index) {
        return indent + box.type + "\n" + // the type is already included and handle child boxes separately
        Object.keys(box).filter(function(key) {
          return key !== "type" && key !== "boxes";
        }).map(function(key) {
          var prefix = indent + "  " + key + ": ", value = box[key];
          if (value instanceof Uint8Array || value instanceof Uint32Array) {
            var bytes = Array.prototype.slice.call(new Uint8Array(value.buffer, value.byteOffset, value.byteLength)).map(function(byte) {
              return " " + ("00" + byte.toString(16)).slice(-2);
            }).join("").match(/.{1,24}/g);
            if (!bytes) {
              return prefix + "<>";
            }
            if (bytes.length === 1) {
              return prefix + "<" + bytes.join("").slice(1) + ">";
            }
            return prefix + "<\n" + bytes.map(function(line) {
              return indent + "  " + line;
            }).join("\n") + "\n" + indent + "  >";
          }
          return prefix + JSON.stringify(value, null, 2).split("\n").map(function(line, index2) {
            if (index2 === 0) {
              return line;
            }
            return indent + "  " + line;
          }).join("\n");
        }).join("\n") + // recursively textify the child boxes
        (box.boxes ? "\n" + _textifyMp(box.boxes, depth + 1) : "");
      }).join("\n");
    };
    module.exports = {
      inspect: inspectMp4,
      textify: _textifyMp,
      parseType,
      findBox,
      parseTraf: parse.traf,
      parseTfdt: parse.tfdt,
      parseHdlr: parse.hdlr,
      parseTfhd: parse.tfhd,
      parseTrun: parse.trun,
      parseSidx: parse.sidx
    };
  }
});

// node_modules/mux.js/es/mp4/samples.js
var require_samples = __commonJS({
  "node_modules/mux.js/es/mp4/samples.js"(exports, module) {
    var _require = require_mp4_inspector();
    var parseTrun2 = _require.parseTrun;
    var _require2 = require_probe();
    var findBox = _require2.findBox;
    var window2 = require_window();
    var getMdatTrafPairs = function getMdatTrafPairs2(segment) {
      var trafs = findBox(segment, ["moof", "traf"]);
      var mdats = findBox(segment, ["mdat"]);
      var mdatTrafPairs = [];
      mdats.forEach(function(mdat, index) {
        var matchingTraf = trafs[index];
        mdatTrafPairs.push({
          mdat,
          traf: matchingTraf
        });
      });
      return mdatTrafPairs;
    };
    var parseSamples = function parseSamples2(truns, baseMediaDecodeTime, tfhd) {
      var currentDts = baseMediaDecodeTime;
      var defaultSampleDuration = tfhd.defaultSampleDuration || 0;
      var defaultSampleSize = tfhd.defaultSampleSize || 0;
      var trackId = tfhd.trackId;
      var allSamples = [];
      truns.forEach(function(trun) {
        var trackRun = parseTrun2(trun);
        var samples = trackRun.samples;
        samples.forEach(function(sample) {
          if (sample.duration === void 0) {
            sample.duration = defaultSampleDuration;
          }
          if (sample.size === void 0) {
            sample.size = defaultSampleSize;
          }
          sample.trackId = trackId;
          sample.dts = currentDts;
          if (sample.compositionTimeOffset === void 0) {
            sample.compositionTimeOffset = 0;
          }
          if (typeof currentDts === "bigint") {
            sample.pts = currentDts + window2.BigInt(sample.compositionTimeOffset);
            currentDts += window2.BigInt(sample.duration);
          } else {
            sample.pts = currentDts + sample.compositionTimeOffset;
            currentDts += sample.duration;
          }
        });
        allSamples = allSamples.concat(samples);
      });
      return allSamples;
    };
    module.exports = {
      getMdatTrafPairs,
      parseSamples
    };
  }
});

// node_modules/mux.js/es/mp4/caption-parser.js
var require_caption_parser = __commonJS({
  "node_modules/mux.js/es/mp4/caption-parser.js"(exports, module) {
    "use strict";
    var discardEmulationPreventionBytes = require_caption_packet_parser().discardEmulationPreventionBytes;
    var CaptionStream = require_caption_stream().CaptionStream;
    var findBox = require_find_box();
    var parseTfdt2 = require_parse_tfdt();
    var parseTfhd2 = require_parse_tfhd();
    var _require = require_samples();
    var getMdatTrafPairs = _require.getMdatTrafPairs;
    var parseSamples = _require.parseSamples;
    var mapToSample = function mapToSample2(offset, samples) {
      var approximateOffset = offset;
      for (var i = 0; i < samples.length; i++) {
        var sample = samples[i];
        if (approximateOffset < sample.size) {
          return sample;
        }
        approximateOffset -= sample.size;
      }
      return null;
    };
    var findSeiNals = function findSeiNals2(avcStream, samples, trackId) {
      var avcView = new DataView(avcStream.buffer, avcStream.byteOffset, avcStream.byteLength), result = {
        logs: [],
        seiNals: []
      }, seiNal, i, length, lastMatchedSample;
      for (i = 0; i + 4 < avcStream.length; i += length) {
        length = avcView.getUint32(i);
        i += 4;
        if (length <= 0) {
          continue;
        }
        switch (avcStream[i] & 31) {
          case 6:
            var data = avcStream.subarray(i + 1, i + 1 + length);
            var matchingSample = mapToSample(i, samples);
            seiNal = {
              nalUnitType: "sei_rbsp",
              size: length,
              data,
              escapedRBSP: discardEmulationPreventionBytes(data),
              trackId
            };
            if (matchingSample) {
              seiNal.pts = matchingSample.pts;
              seiNal.dts = matchingSample.dts;
              lastMatchedSample = matchingSample;
            } else if (lastMatchedSample) {
              seiNal.pts = lastMatchedSample.pts;
              seiNal.dts = lastMatchedSample.dts;
            } else {
              result.logs.push({
                level: "warn",
                message: "We've encountered a nal unit without data at " + i + " for trackId " + trackId + ". See mux.js#223."
              });
              break;
            }
            result.seiNals.push(seiNal);
            break;
          default:
            break;
        }
      }
      return result;
    };
    var parseCaptionNals = function parseCaptionNals2(segment, videoTrackId) {
      var captionNals = {};
      var mdatTrafPairs = getMdatTrafPairs(segment);
      mdatTrafPairs.forEach(function(pair) {
        var mdat = pair.mdat;
        var traf = pair.traf;
        var tfhd = findBox(traf, ["tfhd"]);
        var headerInfo = parseTfhd2(tfhd[0]);
        var trackId = headerInfo.trackId;
        var tfdt = findBox(traf, ["tfdt"]);
        var baseMediaDecodeTime = tfdt.length > 0 ? parseTfdt2(tfdt[0]).baseMediaDecodeTime : 0;
        var truns = findBox(traf, ["trun"]);
        var samples;
        var result;
        if (videoTrackId === trackId && truns.length > 0) {
          samples = parseSamples(truns, baseMediaDecodeTime, headerInfo);
          result = findSeiNals(mdat, samples, trackId);
          if (!captionNals[trackId]) {
            captionNals[trackId] = {
              seiNals: [],
              logs: []
            };
          }
          captionNals[trackId].seiNals = captionNals[trackId].seiNals.concat(result.seiNals);
          captionNals[trackId].logs = captionNals[trackId].logs.concat(result.logs);
        }
      });
      return captionNals;
    };
    var parseEmbeddedCaptions = function parseEmbeddedCaptions2(segment, trackId, timescale) {
      var captionNals;
      if (trackId === null) {
        return null;
      }
      captionNals = parseCaptionNals(segment, trackId);
      var trackNals = captionNals[trackId] || {};
      return {
        seiNals: trackNals.seiNals,
        logs: trackNals.logs,
        timescale
      };
    };
    var CaptionParser = function CaptionParser2() {
      var isInitialized = false;
      var captionStream;
      var segmentCache;
      var trackId;
      var timescale;
      var parsedCaptions;
      var parsingPartial;
      this.isInitialized = function() {
        return isInitialized;
      };
      this.init = function(options) {
        captionStream = new CaptionStream();
        isInitialized = true;
        parsingPartial = options ? options.isPartial : false;
        captionStream.on("data", function(event) {
          event.startTime = event.startPts / timescale;
          event.endTime = event.endPts / timescale;
          parsedCaptions.captions.push(event);
          parsedCaptions.captionStreams[event.stream] = true;
        });
        captionStream.on("log", function(log2) {
          parsedCaptions.logs.push(log2);
        });
      };
      this.isNewInit = function(videoTrackIds, timescales) {
        if (videoTrackIds && videoTrackIds.length === 0 || timescales && typeof timescales === "object" && Object.keys(timescales).length === 0) {
          return false;
        }
        return trackId !== videoTrackIds[0] || timescale !== timescales[trackId];
      };
      this.parse = function(segment, videoTrackIds, timescales) {
        var parsedData;
        if (!this.isInitialized()) {
          return null;
        } else if (!videoTrackIds || !timescales) {
          return null;
        } else if (this.isNewInit(videoTrackIds, timescales)) {
          trackId = videoTrackIds[0];
          timescale = timescales[trackId];
        } else if (trackId === null || !timescale) {
          segmentCache.push(segment);
          return null;
        }
        while (segmentCache.length > 0) {
          var cachedSegment = segmentCache.shift();
          this.parse(cachedSegment, videoTrackIds, timescales);
        }
        parsedData = parseEmbeddedCaptions(segment, trackId, timescale);
        if (parsedData && parsedData.logs) {
          parsedCaptions.logs = parsedCaptions.logs.concat(parsedData.logs);
        }
        if (parsedData === null || !parsedData.seiNals) {
          if (parsedCaptions.logs.length) {
            return {
              logs: parsedCaptions.logs,
              captions: [],
              captionStreams: []
            };
          }
          return null;
        }
        this.pushNals(parsedData.seiNals);
        this.flushStream();
        return parsedCaptions;
      };
      this.pushNals = function(nals) {
        if (!this.isInitialized() || !nals || nals.length === 0) {
          return null;
        }
        nals.forEach(function(nal) {
          captionStream.push(nal);
        });
      };
      this.flushStream = function() {
        if (!this.isInitialized()) {
          return null;
        }
        if (!parsingPartial) {
          captionStream.flush();
        } else {
          captionStream.partialFlush();
        }
      };
      this.clearParsedCaptions = function() {
        parsedCaptions.captions = [];
        parsedCaptions.captionStreams = {};
        parsedCaptions.logs = [];
      };
      this.resetCaptionStream = function() {
        if (!this.isInitialized()) {
          return null;
        }
        captionStream.reset();
      };
      this.clearAllCaptions = function() {
        this.clearParsedCaptions();
        this.resetCaptionStream();
      };
      this.reset = function() {
        segmentCache = [];
        trackId = null;
        timescale = null;
        if (!parsedCaptions) {
          parsedCaptions = {
            captions: [],
            // CC1, CC2, CC3, CC4
            captionStreams: {},
            logs: []
          };
        } else {
          this.clearParsedCaptions();
        }
        this.resetCaptionStream();
      };
      this.reset();
    };
    module.exports = CaptionParser;
  }
});

// node_modules/mux.js/es/mp4/webvtt-parser.js
var require_webvtt_parser = __commonJS({
  "node_modules/mux.js/es/mp4/webvtt-parser.js"(exports, module) {
    var _require = require_mp4_inspector();
    var parseTfdt2 = _require.parseTfdt;
    var findBox = require_find_box();
    var _require2 = require_probe();
    var getTimescaleFromMediaHeader = _require2.getTimescaleFromMediaHeader;
    var _require3 = require_samples();
    var parseSamples = _require3.parseSamples;
    var getMdatTrafPairs = _require3.getMdatTrafPairs;
    var WebVttParser = function WebVttParser2() {
      var timescale = 9e4;
      this.init = function(segment) {
        var mdhd = findBox(segment, ["moov", "trak", "mdia", "mdhd"])[0];
        if (mdhd) {
          timescale = getTimescaleFromMediaHeader(mdhd);
        }
      };
      this.parseSegment = function(segment) {
        var vttCues = [];
        var mdatTrafPairs = getMdatTrafPairs(segment);
        var baseMediaDecodeTime = 0;
        mdatTrafPairs.forEach(function(pair) {
          var mdatBox = pair.mdat;
          var trafBox = pair.traf;
          var tfdtBox = findBox(trafBox, ["tfdt"])[0];
          var tfhdBox = findBox(trafBox, ["tfhd"])[0];
          var trunBoxes = findBox(trafBox, ["trun"]);
          if (tfdtBox) {
            var tfdt = parseTfdt2(tfdtBox);
            baseMediaDecodeTime = tfdt.baseMediaDecodeTime;
          }
          if (trunBoxes.length && tfhdBox) {
            var samples = parseSamples(trunBoxes, baseMediaDecodeTime, tfhdBox);
            var mdatOffset = 0;
            samples.forEach(function(sample) {
              var UTF_8 = "utf-8";
              var textDecoder = new TextDecoder(UTF_8);
              var sampleData = mdatBox.slice(mdatOffset, mdatOffset + sample.size);
              var vtteBox = findBox(sampleData, ["vtte"])[0];
              if (vtteBox) {
                mdatOffset += sample.size;
                return;
              }
              var vttcBoxes = findBox(sampleData, ["vttc"]);
              vttcBoxes.forEach(function(vttcBox) {
                var paylBox = findBox(vttcBox, ["payl"])[0];
                var sttgBox = findBox(vttcBox, ["sttg"])[0];
                var start = sample.pts / timescale;
                var end = (sample.pts + sample.duration) / timescale;
                var cueText, settings;
                if (paylBox) {
                  try {
                    cueText = textDecoder.decode(paylBox);
                  } catch (e) {
                    console.error(e);
                  }
                }
                if (sttgBox) {
                  try {
                    settings = textDecoder.decode(sttgBox);
                  } catch (e) {
                    console.error(e);
                  }
                }
                if (sample.duration && cueText) {
                  vttCues.push({
                    cueText,
                    start,
                    end,
                    settings
                  });
                }
              });
              mdatOffset += sample.size;
            });
          }
        });
        return vttCues;
      };
    };
    module.exports = WebVttParser;
  }
});

// node_modules/mux.js/es/mp4/index.js
var require_mp4 = __commonJS({
  "node_modules/mux.js/es/mp4/index.js"(exports, module) {
    module.exports = {
      generator: require_mp4_generator(),
      probe: require_probe(),
      Transmuxer: require_transmuxer().Transmuxer,
      AudioSegmentStream: require_transmuxer().AudioSegmentStream,
      VideoSegmentStream: require_transmuxer().VideoSegmentStream,
      CaptionParser: require_caption_parser(),
      WebVttParser: require_webvtt_parser()
    };
  }
});

// node_modules/mux.js/es/flv/flv-tag.js
var require_flv_tag = __commonJS({
  "node_modules/mux.js/es/flv/flv-tag.js"(exports, module) {
    "use strict";
    var _FlvTag;
    _FlvTag = function FlvTag(type, extraData) {
      var adHoc = 0, bufferStartSize = 16384, prepareWrite = function prepareWrite2(flv, count) {
        var bytes, minLength = flv.position + count;
        if (minLength < flv.bytes.byteLength) {
          return;
        }
        bytes = new Uint8Array(minLength * 2);
        bytes.set(flv.bytes.subarray(0, flv.position), 0);
        flv.bytes = bytes;
        flv.view = new DataView(flv.bytes.buffer);
      }, widthBytes = _FlvTag.widthBytes || new Uint8Array("width".length), heightBytes = _FlvTag.heightBytes || new Uint8Array("height".length), videocodecidBytes = _FlvTag.videocodecidBytes || new Uint8Array("videocodecid".length), i;
      if (!_FlvTag.widthBytes) {
        for (i = 0; i < "width".length; i++) {
          widthBytes[i] = "width".charCodeAt(i);
        }
        for (i = 0; i < "height".length; i++) {
          heightBytes[i] = "height".charCodeAt(i);
        }
        for (i = 0; i < "videocodecid".length; i++) {
          videocodecidBytes[i] = "videocodecid".charCodeAt(i);
        }
        _FlvTag.widthBytes = widthBytes;
        _FlvTag.heightBytes = heightBytes;
        _FlvTag.videocodecidBytes = videocodecidBytes;
      }
      this.keyFrame = false;
      switch (type) {
        case _FlvTag.VIDEO_TAG:
          this.length = 16;
          bufferStartSize *= 6;
          break;
        case _FlvTag.AUDIO_TAG:
          this.length = 13;
          this.keyFrame = true;
          break;
        case _FlvTag.METADATA_TAG:
          this.length = 29;
          this.keyFrame = true;
          break;
        default:
          throw new Error("Unknown FLV tag type");
      }
      this.bytes = new Uint8Array(bufferStartSize);
      this.view = new DataView(this.bytes.buffer);
      this.bytes[0] = type;
      this.position = this.length;
      this.keyFrame = extraData;
      this.pts = 0;
      this.dts = 0;
      this.writeBytes = function(bytes, offset, length) {
        var start = offset || 0, end;
        length = length || bytes.byteLength;
        end = start + length;
        prepareWrite(this, length);
        this.bytes.set(bytes.subarray(start, end), this.position);
        this.position += length;
        this.length = Math.max(this.length, this.position);
      };
      this.writeByte = function(byte) {
        prepareWrite(this, 1);
        this.bytes[this.position] = byte;
        this.position++;
        this.length = Math.max(this.length, this.position);
      };
      this.writeShort = function(short) {
        prepareWrite(this, 2);
        this.view.setUint16(this.position, short);
        this.position += 2;
        this.length = Math.max(this.length, this.position);
      };
      this.negIndex = function(pos) {
        return this.bytes[this.length - pos];
      };
      this.nalUnitSize = function() {
        if (adHoc === 0) {
          return 0;
        }
        return this.length - (adHoc + 4);
      };
      this.startNalUnit = function() {
        if (adHoc > 0) {
          throw new Error("Attempted to create new NAL wihout closing the old one");
        }
        adHoc = this.length;
        this.length += 4;
        this.position = this.length;
      };
      this.endNalUnit = function(nalContainer) {
        var nalStart, nalLength;
        if (this.length === adHoc + 4) {
          this.length -= 4;
        } else if (adHoc > 0) {
          nalStart = adHoc + 4;
          nalLength = this.length - nalStart;
          this.position = adHoc;
          this.view.setUint32(this.position, nalLength);
          this.position = this.length;
          if (nalContainer) {
            nalContainer.push(this.bytes.subarray(nalStart, nalStart + nalLength));
          }
        }
        adHoc = 0;
      };
      this.writeMetaDataDouble = function(key, val) {
        var i2;
        prepareWrite(this, 2 + key.length + 9);
        this.view.setUint16(this.position, key.length);
        this.position += 2;
        if (key === "width") {
          this.bytes.set(widthBytes, this.position);
          this.position += 5;
        } else if (key === "height") {
          this.bytes.set(heightBytes, this.position);
          this.position += 6;
        } else if (key === "videocodecid") {
          this.bytes.set(videocodecidBytes, this.position);
          this.position += 12;
        } else {
          for (i2 = 0; i2 < key.length; i2++) {
            this.bytes[this.position] = key.charCodeAt(i2);
            this.position++;
          }
        }
        this.position++;
        this.view.setFloat64(this.position, val);
        this.position += 8;
        this.length = Math.max(this.length, this.position);
        ++adHoc;
      };
      this.writeMetaDataBoolean = function(key, val) {
        var i2;
        prepareWrite(this, 2);
        this.view.setUint16(this.position, key.length);
        this.position += 2;
        for (i2 = 0; i2 < key.length; i2++) {
          prepareWrite(this, 1);
          this.bytes[this.position] = key.charCodeAt(i2);
          this.position++;
        }
        prepareWrite(this, 2);
        this.view.setUint8(this.position, 1);
        this.position++;
        this.view.setUint8(this.position, val ? 1 : 0);
        this.position++;
        this.length = Math.max(this.length, this.position);
        ++adHoc;
      };
      this.finalize = function() {
        var dtsDelta, len;
        switch (this.bytes[0]) {
          // Video Data
          case _FlvTag.VIDEO_TAG:
            this.bytes[11] = (this.keyFrame || extraData ? 16 : 32) | 7;
            this.bytes[12] = extraData ? 0 : 1;
            dtsDelta = this.pts - this.dts;
            this.bytes[13] = (dtsDelta & 16711680) >>> 16;
            this.bytes[14] = (dtsDelta & 65280) >>> 8;
            this.bytes[15] = (dtsDelta & 255) >>> 0;
            break;
          case _FlvTag.AUDIO_TAG:
            this.bytes[11] = 175;
            this.bytes[12] = extraData ? 0 : 1;
            break;
          case _FlvTag.METADATA_TAG:
            this.position = 11;
            this.view.setUint8(this.position, 2);
            this.position++;
            this.view.setUint16(this.position, 10);
            this.position += 2;
            this.bytes.set([111, 110, 77, 101, 116, 97, 68, 97, 116, 97], this.position);
            this.position += 10;
            this.bytes[this.position] = 8;
            this.position++;
            this.view.setUint32(this.position, adHoc);
            this.position = this.length;
            this.bytes.set([0, 0, 9], this.position);
            this.position += 3;
            this.length = this.position;
            break;
        }
        len = this.length - 11;
        this.bytes[1] = (len & 16711680) >>> 16;
        this.bytes[2] = (len & 65280) >>> 8;
        this.bytes[3] = (len & 255) >>> 0;
        this.bytes[4] = (this.dts & 16711680) >>> 16;
        this.bytes[5] = (this.dts & 65280) >>> 8;
        this.bytes[6] = (this.dts & 255) >>> 0;
        this.bytes[7] = (this.dts & 4278190080) >>> 24;
        this.bytes[8] = 0;
        this.bytes[9] = 0;
        this.bytes[10] = 0;
        prepareWrite(this, 4);
        this.view.setUint32(this.length, this.length);
        this.length += 4;
        this.position += 4;
        this.bytes = this.bytes.subarray(0, this.length);
        this.frameTime = _FlvTag.frameTime(this.bytes);
        return this;
      };
    };
    _FlvTag.AUDIO_TAG = 8;
    _FlvTag.VIDEO_TAG = 9;
    _FlvTag.METADATA_TAG = 18;
    _FlvTag.isAudioFrame = function(tag) {
      return _FlvTag.AUDIO_TAG === tag[0];
    };
    _FlvTag.isVideoFrame = function(tag) {
      return _FlvTag.VIDEO_TAG === tag[0];
    };
    _FlvTag.isMetaData = function(tag) {
      return _FlvTag.METADATA_TAG === tag[0];
    };
    _FlvTag.isKeyFrame = function(tag) {
      if (_FlvTag.isVideoFrame(tag)) {
        return tag[11] === 23;
      }
      if (_FlvTag.isAudioFrame(tag)) {
        return true;
      }
      if (_FlvTag.isMetaData(tag)) {
        return true;
      }
      return false;
    };
    _FlvTag.frameTime = function(tag) {
      var pts = tag[4] << 16;
      pts |= tag[5] << 8;
      pts |= tag[6] << 0;
      pts |= tag[7] << 24;
      return pts;
    };
    module.exports = _FlvTag;
  }
});

// node_modules/mux.js/es/flv/coalesce-stream.js
var require_coalesce_stream = __commonJS({
  "node_modules/mux.js/es/flv/coalesce-stream.js"(exports, module) {
    "use strict";
    var Stream = require_stream();
    var CoalesceStream = function CoalesceStream2(options) {
      this.numberOfTracks = 0;
      this.metadataStream = options.metadataStream;
      this.videoTags = [];
      this.audioTags = [];
      this.videoTrack = null;
      this.audioTrack = null;
      this.pendingCaptions = [];
      this.pendingMetadata = [];
      this.pendingTracks = 0;
      this.processedTracks = 0;
      CoalesceStream2.prototype.init.call(this);
      this.push = function(output) {
        if (output.content || output.text) {
          return this.pendingCaptions.push(output);
        }
        if (output.frames) {
          return this.pendingMetadata.push(output);
        }
        if (output.track.type === "video") {
          this.videoTrack = output.track;
          this.videoTags = output.tags;
          this.pendingTracks++;
        }
        if (output.track.type === "audio") {
          this.audioTrack = output.track;
          this.audioTags = output.tags;
          this.pendingTracks++;
        }
      };
    };
    CoalesceStream.prototype = new Stream();
    CoalesceStream.prototype.flush = function(flushSource) {
      var id3, caption, i, timelineStartPts, event = {
        tags: {},
        captions: [],
        captionStreams: {},
        metadata: []
      };
      if (this.pendingTracks < this.numberOfTracks) {
        if (flushSource !== "VideoSegmentStream" && flushSource !== "AudioSegmentStream") {
          return;
        } else if (this.pendingTracks === 0) {
          this.processedTracks++;
          if (this.processedTracks < this.numberOfTracks) {
            return;
          }
        }
      }
      this.processedTracks += this.pendingTracks;
      this.pendingTracks = 0;
      if (this.processedTracks < this.numberOfTracks) {
        return;
      }
      if (this.videoTrack) {
        timelineStartPts = this.videoTrack.timelineStartInfo.pts;
      } else if (this.audioTrack) {
        timelineStartPts = this.audioTrack.timelineStartInfo.pts;
      }
      event.tags.videoTags = this.videoTags;
      event.tags.audioTags = this.audioTags;
      for (i = 0; i < this.pendingCaptions.length; i++) {
        caption = this.pendingCaptions[i];
        caption.startTime = caption.startPts - timelineStartPts;
        caption.startTime /= 9e4;
        caption.endTime = caption.endPts - timelineStartPts;
        caption.endTime /= 9e4;
        event.captionStreams[caption.stream] = true;
        event.captions.push(caption);
      }
      for (i = 0; i < this.pendingMetadata.length; i++) {
        id3 = this.pendingMetadata[i];
        id3.cueTime = id3.pts - timelineStartPts;
        id3.cueTime /= 9e4;
        event.metadata.push(id3);
      }
      event.metadata.dispatchType = this.metadataStream.dispatchType;
      this.videoTrack = null;
      this.audioTrack = null;
      this.videoTags = [];
      this.audioTags = [];
      this.pendingCaptions.length = 0;
      this.pendingMetadata.length = 0;
      this.pendingTracks = 0;
      this.processedTracks = 0;
      this.trigger("data", event);
      this.trigger("done");
    };
    module.exports = CoalesceStream;
  }
});

// node_modules/mux.js/es/flv/tag-list.js
var require_tag_list = __commonJS({
  "node_modules/mux.js/es/flv/tag-list.js"(exports, module) {
    "use strict";
    var TagList = function TagList2() {
      var self2 = this;
      this.list = [];
      this.push = function(tag) {
        this.list.push({
          bytes: tag.bytes,
          dts: tag.dts,
          pts: tag.pts,
          keyFrame: tag.keyFrame,
          metaDataTag: tag.metaDataTag
        });
      };
      Object.defineProperty(this, "length", {
        get: function get() {
          return self2.list.length;
        }
      });
    };
    module.exports = TagList;
  }
});

// node_modules/mux.js/es/flv/transmuxer.js
var require_transmuxer2 = __commonJS({
  "node_modules/mux.js/es/flv/transmuxer.js"(exports, module) {
    "use strict";
    var Stream = require_stream();
    var FlvTag = require_flv_tag();
    var m2ts = require_m2ts();
    var AdtsStream = require_adts();
    var H264Stream = require_h264().H264Stream;
    var CoalesceStream = require_coalesce_stream();
    var TagList = require_tag_list();
    var _Transmuxer;
    var _VideoSegmentStream;
    var _AudioSegmentStream;
    var collectTimelineInfo;
    var metaDataTag;
    var extraDataTag;
    collectTimelineInfo = function collectTimelineInfo2(track, data) {
      if (typeof data.pts === "number") {
        if (track.timelineStartInfo.pts === void 0) {
          track.timelineStartInfo.pts = data.pts;
        } else {
          track.timelineStartInfo.pts = Math.min(track.timelineStartInfo.pts, data.pts);
        }
      }
      if (typeof data.dts === "number") {
        if (track.timelineStartInfo.dts === void 0) {
          track.timelineStartInfo.dts = data.dts;
        } else {
          track.timelineStartInfo.dts = Math.min(track.timelineStartInfo.dts, data.dts);
        }
      }
    };
    metaDataTag = function metaDataTag2(track, pts) {
      var tag = new FlvTag(FlvTag.METADATA_TAG);
      tag.dts = pts;
      tag.pts = pts;
      tag.writeMetaDataDouble("videocodecid", 7);
      tag.writeMetaDataDouble("width", track.width);
      tag.writeMetaDataDouble("height", track.height);
      return tag;
    };
    extraDataTag = function extraDataTag2(track, pts) {
      var i, tag = new FlvTag(FlvTag.VIDEO_TAG, true);
      tag.dts = pts;
      tag.pts = pts;
      tag.writeByte(1);
      tag.writeByte(track.profileIdc);
      tag.writeByte(track.profileCompatibility);
      tag.writeByte(track.levelIdc);
      tag.writeByte(252 | 3);
      tag.writeByte(224 | 1);
      tag.writeShort(track.sps[0].length);
      tag.writeBytes(track.sps[0]);
      tag.writeByte(track.pps.length);
      for (i = 0; i < track.pps.length; ++i) {
        tag.writeShort(track.pps[i].length);
        tag.writeBytes(track.pps[i]);
      }
      return tag;
    };
    _AudioSegmentStream = function AudioSegmentStream(track) {
      var adtsFrames = [], videoKeyFrames = [], oldExtraData;
      _AudioSegmentStream.prototype.init.call(this);
      this.push = function(data) {
        collectTimelineInfo(track, data);
        if (track) {
          track.audioobjecttype = data.audioobjecttype;
          track.channelcount = data.channelcount;
          track.samplerate = data.samplerate;
          track.samplingfrequencyindex = data.samplingfrequencyindex;
          track.samplesize = data.samplesize;
          track.extraData = track.audioobjecttype << 11 | track.samplingfrequencyindex << 7 | track.channelcount << 3;
        }
        data.pts = Math.round(data.pts / 90);
        data.dts = Math.round(data.dts / 90);
        adtsFrames.push(data);
      };
      this.flush = function() {
        var currentFrame, adtsFrame, lastMetaPts, tags = new TagList();
        if (adtsFrames.length === 0) {
          this.trigger("done", "AudioSegmentStream");
          return;
        }
        lastMetaPts = -Infinity;
        while (adtsFrames.length) {
          currentFrame = adtsFrames.shift();
          if (videoKeyFrames.length && currentFrame.pts >= videoKeyFrames[0]) {
            lastMetaPts = videoKeyFrames.shift();
            this.writeMetaDataTags(tags, lastMetaPts);
          }
          if (track.extraData !== oldExtraData || currentFrame.pts - lastMetaPts >= 1e3) {
            this.writeMetaDataTags(tags, currentFrame.pts);
            oldExtraData = track.extraData;
            lastMetaPts = currentFrame.pts;
          }
          adtsFrame = new FlvTag(FlvTag.AUDIO_TAG);
          adtsFrame.pts = currentFrame.pts;
          adtsFrame.dts = currentFrame.dts;
          adtsFrame.writeBytes(currentFrame.data);
          tags.push(adtsFrame.finalize());
        }
        videoKeyFrames.length = 0;
        oldExtraData = null;
        this.trigger("data", {
          track,
          tags: tags.list
        });
        this.trigger("done", "AudioSegmentStream");
      };
      this.writeMetaDataTags = function(tags, pts) {
        var adtsFrame;
        adtsFrame = new FlvTag(FlvTag.METADATA_TAG);
        adtsFrame.pts = pts;
        adtsFrame.dts = pts;
        adtsFrame.writeMetaDataDouble("audiocodecid", 10);
        adtsFrame.writeMetaDataBoolean("stereo", track.channelcount === 2);
        adtsFrame.writeMetaDataDouble("audiosamplerate", track.samplerate);
        adtsFrame.writeMetaDataDouble("audiosamplesize", 16);
        tags.push(adtsFrame.finalize());
        adtsFrame = new FlvTag(FlvTag.AUDIO_TAG, true);
        adtsFrame.pts = pts;
        adtsFrame.dts = pts;
        adtsFrame.view.setUint16(adtsFrame.position, track.extraData);
        adtsFrame.position += 2;
        adtsFrame.length = Math.max(adtsFrame.length, adtsFrame.position);
        tags.push(adtsFrame.finalize());
      };
      this.onVideoKeyFrame = function(pts) {
        videoKeyFrames.push(pts);
      };
    };
    _AudioSegmentStream.prototype = new Stream();
    _VideoSegmentStream = function VideoSegmentStream(track) {
      var nalUnits = [], config, h264Frame;
      _VideoSegmentStream.prototype.init.call(this);
      this.finishFrame = function(tags, frame) {
        if (!frame) {
          return;
        }
        if (config && track && track.newMetadata && (frame.keyFrame || tags.length === 0)) {
          var metaTag = metaDataTag(config, frame.dts).finalize();
          var extraTag = extraDataTag(track, frame.dts).finalize();
          metaTag.metaDataTag = extraTag.metaDataTag = true;
          tags.push(metaTag);
          tags.push(extraTag);
          track.newMetadata = false;
          this.trigger("keyframe", frame.dts);
        }
        frame.endNalUnit();
        tags.push(frame.finalize());
        h264Frame = null;
      };
      this.push = function(data) {
        collectTimelineInfo(track, data);
        data.pts = Math.round(data.pts / 90);
        data.dts = Math.round(data.dts / 90);
        nalUnits.push(data);
      };
      this.flush = function() {
        var currentNal, tags = new TagList();
        while (nalUnits.length) {
          if (nalUnits[0].nalUnitType === "access_unit_delimiter_rbsp") {
            break;
          }
          nalUnits.shift();
        }
        if (nalUnits.length === 0) {
          this.trigger("done", "VideoSegmentStream");
          return;
        }
        while (nalUnits.length) {
          currentNal = nalUnits.shift();
          if (currentNal.nalUnitType === "seq_parameter_set_rbsp") {
            track.newMetadata = true;
            config = currentNal.config;
            track.width = config.width;
            track.height = config.height;
            track.sps = [currentNal.data];
            track.profileIdc = config.profileIdc;
            track.levelIdc = config.levelIdc;
            track.profileCompatibility = config.profileCompatibility;
            h264Frame.endNalUnit();
          } else if (currentNal.nalUnitType === "pic_parameter_set_rbsp") {
            track.newMetadata = true;
            track.pps = [currentNal.data];
            h264Frame.endNalUnit();
          } else if (currentNal.nalUnitType === "access_unit_delimiter_rbsp") {
            if (h264Frame) {
              this.finishFrame(tags, h264Frame);
            }
            h264Frame = new FlvTag(FlvTag.VIDEO_TAG);
            h264Frame.pts = currentNal.pts;
            h264Frame.dts = currentNal.dts;
          } else {
            if (currentNal.nalUnitType === "slice_layer_without_partitioning_rbsp_idr") {
              h264Frame.keyFrame = true;
            }
            h264Frame.endNalUnit();
          }
          h264Frame.startNalUnit();
          h264Frame.writeBytes(currentNal.data);
        }
        if (h264Frame) {
          this.finishFrame(tags, h264Frame);
        }
        this.trigger("data", {
          track,
          tags: tags.list
        });
        this.trigger("done", "VideoSegmentStream");
      };
    };
    _VideoSegmentStream.prototype = new Stream();
    _Transmuxer = function Transmuxer(options) {
      var self2 = this, packetStream, parseStream, elementaryStream, videoTimestampRolloverStream, audioTimestampRolloverStream, timedMetadataTimestampRolloverStream, adtsStream, h264Stream, videoSegmentStream, audioSegmentStream, captionStream, coalesceStream;
      _Transmuxer.prototype.init.call(this);
      options = options || {};
      this.metadataStream = new m2ts.MetadataStream();
      options.metadataStream = this.metadataStream;
      packetStream = new m2ts.TransportPacketStream();
      parseStream = new m2ts.TransportParseStream();
      elementaryStream = new m2ts.ElementaryStream();
      videoTimestampRolloverStream = new m2ts.TimestampRolloverStream("video");
      audioTimestampRolloverStream = new m2ts.TimestampRolloverStream("audio");
      timedMetadataTimestampRolloverStream = new m2ts.TimestampRolloverStream("timed-metadata");
      adtsStream = new AdtsStream();
      h264Stream = new H264Stream();
      coalesceStream = new CoalesceStream(options);
      packetStream.pipe(parseStream).pipe(elementaryStream);
      elementaryStream.pipe(videoTimestampRolloverStream).pipe(h264Stream);
      elementaryStream.pipe(audioTimestampRolloverStream).pipe(adtsStream);
      elementaryStream.pipe(timedMetadataTimestampRolloverStream).pipe(this.metadataStream).pipe(coalesceStream);
      captionStream = new m2ts.CaptionStream(options);
      h264Stream.pipe(captionStream).pipe(coalesceStream);
      elementaryStream.on("data", function(data) {
        var i, videoTrack, audioTrack;
        if (data.type === "metadata") {
          i = data.tracks.length;
          while (i--) {
            if (data.tracks[i].type === "video") {
              videoTrack = data.tracks[i];
            } else if (data.tracks[i].type === "audio") {
              audioTrack = data.tracks[i];
            }
          }
          if (videoTrack && !videoSegmentStream) {
            coalesceStream.numberOfTracks++;
            videoSegmentStream = new _VideoSegmentStream(videoTrack);
            h264Stream.pipe(videoSegmentStream).pipe(coalesceStream);
          }
          if (audioTrack && !audioSegmentStream) {
            coalesceStream.numberOfTracks++;
            audioSegmentStream = new _AudioSegmentStream(audioTrack);
            adtsStream.pipe(audioSegmentStream).pipe(coalesceStream);
            if (videoSegmentStream) {
              videoSegmentStream.on("keyframe", audioSegmentStream.onVideoKeyFrame);
            }
          }
        }
      });
      this.push = function(data) {
        packetStream.push(data);
      };
      this.flush = function() {
        packetStream.flush();
      };
      this.resetCaptions = function() {
        captionStream.reset();
      };
      coalesceStream.on("data", function(event) {
        self2.trigger("data", event);
      });
      coalesceStream.on("done", function() {
        self2.trigger("done");
      });
    };
    _Transmuxer.prototype = new Stream();
    module.exports = _Transmuxer;
  }
});

// node_modules/mux.js/es/flv/flv-header.js
var require_flv_header = __commonJS({
  "node_modules/mux.js/es/flv/flv-header.js"(exports, module) {
    "use strict";
    var FlvTag = require_flv_tag();
    var getFlvHeader = function getFlvHeader2(duration, audio, video) {
      var headBytes = new Uint8Array(3 + 1 + 1 + 4), head = new DataView(headBytes.buffer), metadata, result, metadataLength;
      duration = duration || 0;
      audio = audio === void 0 ? true : audio;
      video = video === void 0 ? true : video;
      head.setUint8(0, 70);
      head.setUint8(1, 76);
      head.setUint8(2, 86);
      head.setUint8(3, 1);
      head.setUint8(4, (audio ? 4 : 0) | (video ? 1 : 0));
      head.setUint32(5, headBytes.byteLength);
      if (duration <= 0) {
        result = new Uint8Array(headBytes.byteLength + 4);
        result.set(headBytes);
        result.set([0, 0, 0, 0], headBytes.byteLength);
        return result;
      }
      metadata = new FlvTag(FlvTag.METADATA_TAG);
      metadata.pts = metadata.dts = 0;
      metadata.writeMetaDataDouble("duration", duration);
      metadataLength = metadata.finalize().length;
      result = new Uint8Array(headBytes.byteLength + metadataLength);
      result.set(headBytes);
      result.set(head.byteLength, metadataLength);
      return result;
    };
    module.exports = getFlvHeader;
  }
});

// node_modules/mux.js/es/flv/index.js
var require_flv = __commonJS({
  "node_modules/mux.js/es/flv/index.js"(exports, module) {
    module.exports = {
      tag: require_flv_tag(),
      Transmuxer: require_transmuxer2(),
      getFlvHeader: require_flv_header()
    };
  }
});

// node_modules/mux.js/es/m2ts/index.js
var require_m2ts2 = __commonJS({
  "node_modules/mux.js/es/m2ts/index.js"(exports, module) {
    module.exports = require_m2ts();
  }
});

// node_modules/mux.js/es/partial/audio-segment-stream.js
var require_audio_segment_stream = __commonJS({
  "node_modules/mux.js/es/partial/audio-segment-stream.js"(exports, module) {
    "use strict";
    var Stream = require_stream();
    var mp4 = require_mp4_generator();
    var audioFrameUtils = require_audio_frame_utils();
    var trackInfo2 = require_track_decode_info();
    var ONE_SECOND_IN_TS = require_clock().ONE_SECOND_IN_TS;
    var AUDIO_PROPERTIES = require_audio_properties();
    var AudioSegmentStream = function AudioSegmentStream2(track, options) {
      var adtsFrames = [], sequenceNumber = 0, earliestAllowedDts = 0, audioAppendStartTs = 0, videoBaseMediaDecodeTime = Infinity, segmentStartPts = null, segmentEndPts = null;
      options = options || {};
      AudioSegmentStream2.prototype.init.call(this);
      this.push = function(data) {
        trackInfo2.collectDtsInfo(track, data);
        if (track) {
          AUDIO_PROPERTIES.forEach(function(prop) {
            track[prop] = data[prop];
          });
        }
        adtsFrames.push(data);
      };
      this.setEarliestDts = function(earliestDts) {
        earliestAllowedDts = earliestDts;
      };
      this.setVideoBaseMediaDecodeTime = function(baseMediaDecodeTime) {
        videoBaseMediaDecodeTime = baseMediaDecodeTime;
      };
      this.setAudioAppendStart = function(timestamp) {
        audioAppendStartTs = timestamp;
      };
      this.processFrames_ = function() {
        var frames, moof, mdat, boxes, timingInfo;
        if (adtsFrames.length === 0) {
          return;
        }
        frames = audioFrameUtils.trimAdtsFramesByEarliestDts(adtsFrames, track, earliestAllowedDts);
        if (frames.length === 0) {
          return;
        }
        track.baseMediaDecodeTime = trackInfo2.calculateTrackBaseMediaDecodeTime(track, options.keepOriginalTimestamps);
        audioFrameUtils.prefixWithSilence(track, frames, audioAppendStartTs, videoBaseMediaDecodeTime);
        track.samples = audioFrameUtils.generateSampleTable(frames);
        mdat = mp4.mdat(audioFrameUtils.concatenateFrameData(frames));
        adtsFrames = [];
        moof = mp4.moof(sequenceNumber, [track]);
        sequenceNumber++;
        track.initSegment = mp4.initSegment([track]);
        boxes = new Uint8Array(moof.byteLength + mdat.byteLength);
        boxes.set(moof);
        boxes.set(mdat, moof.byteLength);
        trackInfo2.clearDtsInfo(track);
        if (segmentStartPts === null) {
          segmentEndPts = segmentStartPts = frames[0].pts;
        }
        segmentEndPts += frames.length * (ONE_SECOND_IN_TS * 1024 / track.samplerate);
        timingInfo = {
          start: segmentStartPts
        };
        this.trigger("timingInfo", timingInfo);
        this.trigger("data", {
          track,
          boxes
        });
      };
      this.flush = function() {
        this.processFrames_();
        this.trigger("timingInfo", {
          start: segmentStartPts,
          end: segmentEndPts
        });
        this.resetTiming_();
        this.trigger("done", "AudioSegmentStream");
      };
      this.partialFlush = function() {
        this.processFrames_();
        this.trigger("partialdone", "AudioSegmentStream");
      };
      this.endTimeline = function() {
        this.flush();
        this.trigger("endedtimeline", "AudioSegmentStream");
      };
      this.resetTiming_ = function() {
        trackInfo2.clearDtsInfo(track);
        segmentStartPts = null;
        segmentEndPts = null;
      };
      this.reset = function() {
        this.resetTiming_();
        adtsFrames = [];
        this.trigger("reset");
      };
    };
    AudioSegmentStream.prototype = new Stream();
    module.exports = AudioSegmentStream;
  }
});

// node_modules/mux.js/es/partial/video-segment-stream.js
var require_video_segment_stream = __commonJS({
  "node_modules/mux.js/es/partial/video-segment-stream.js"(exports, module) {
    "use strict";
    var Stream = require_stream();
    var mp4 = require_mp4_generator();
    var trackInfo2 = require_track_decode_info();
    var frameUtils = require_frame_utils();
    var VIDEO_PROPERTIES = require_video_properties();
    var VideoSegmentStream = function VideoSegmentStream2(track, options) {
      var sequenceNumber = 0, nalUnits = [], frameCache = [], config, pps, segmentStartPts = null, segmentEndPts = null, gops, ensureNextFrameIsKeyFrame = true;
      options = options || {};
      VideoSegmentStream2.prototype.init.call(this);
      this.push = function(nalUnit) {
        trackInfo2.collectDtsInfo(track, nalUnit);
        if (typeof track.timelineStartInfo.dts === "undefined") {
          track.timelineStartInfo.dts = nalUnit.dts;
        }
        if (nalUnit.nalUnitType === "seq_parameter_set_rbsp" && !config) {
          config = nalUnit.config;
          track.sps = [nalUnit.data];
          VIDEO_PROPERTIES.forEach(function(prop) {
            track[prop] = config[prop];
          }, this);
        }
        if (nalUnit.nalUnitType === "pic_parameter_set_rbsp" && !pps) {
          pps = nalUnit.data;
          track.pps = [nalUnit.data];
        }
        nalUnits.push(nalUnit);
      };
      this.processNals_ = function(cacheLastFrame) {
        var i;
        nalUnits = frameCache.concat(nalUnits);
        while (nalUnits.length) {
          if (nalUnits[0].nalUnitType === "access_unit_delimiter_rbsp") {
            break;
          }
          nalUnits.shift();
        }
        if (nalUnits.length === 0) {
          return;
        }
        var frames = frameUtils.groupNalsIntoFrames(nalUnits);
        if (!frames.length) {
          return;
        }
        frameCache = frames[frames.length - 1];
        if (cacheLastFrame) {
          frames.pop();
          frames.duration -= frameCache.duration;
          frames.nalCount -= frameCache.length;
          frames.byteLength -= frameCache.byteLength;
        }
        if (!frames.length) {
          nalUnits = [];
          return;
        }
        this.trigger("timelineStartInfo", track.timelineStartInfo);
        if (ensureNextFrameIsKeyFrame) {
          gops = frameUtils.groupFramesIntoGops(frames);
          if (!gops[0][0].keyFrame) {
            gops = frameUtils.extendFirstKeyFrame(gops);
            if (!gops[0][0].keyFrame) {
              nalUnits = [].concat.apply([], frames).concat(frameCache);
              frameCache = [];
              return;
            }
            frames = [].concat.apply([], gops);
            frames.duration = gops.duration;
          }
          ensureNextFrameIsKeyFrame = false;
        }
        if (segmentStartPts === null) {
          segmentStartPts = frames[0].pts;
          segmentEndPts = segmentStartPts;
        }
        segmentEndPts += frames.duration;
        this.trigger("timingInfo", {
          start: segmentStartPts,
          end: segmentEndPts
        });
        for (i = 0; i < frames.length; i++) {
          var frame = frames[i];
          track.samples = frameUtils.generateSampleTableForFrame(frame);
          var mdat = mp4.mdat(frameUtils.concatenateNalDataForFrame(frame));
          trackInfo2.clearDtsInfo(track);
          trackInfo2.collectDtsInfo(track, frame);
          track.baseMediaDecodeTime = trackInfo2.calculateTrackBaseMediaDecodeTime(track, options.keepOriginalTimestamps);
          var moof = mp4.moof(sequenceNumber, [track]);
          sequenceNumber++;
          track.initSegment = mp4.initSegment([track]);
          var boxes = new Uint8Array(moof.byteLength + mdat.byteLength);
          boxes.set(moof);
          boxes.set(mdat, moof.byteLength);
          this.trigger("data", {
            track,
            boxes,
            sequence: sequenceNumber,
            videoFrameDts: frame.dts,
            videoFramePts: frame.pts
          });
        }
        nalUnits = [];
      };
      this.resetTimingAndConfig_ = function() {
        config = void 0;
        pps = void 0;
        segmentStartPts = null;
        segmentEndPts = null;
      };
      this.partialFlush = function() {
        this.processNals_(true);
        this.trigger("partialdone", "VideoSegmentStream");
      };
      this.flush = function() {
        this.processNals_(false);
        this.resetTimingAndConfig_();
        this.trigger("done", "VideoSegmentStream");
      };
      this.endTimeline = function() {
        this.flush();
        this.trigger("endedtimeline", "VideoSegmentStream");
      };
      this.reset = function() {
        this.resetTimingAndConfig_();
        frameCache = [];
        nalUnits = [];
        ensureNextFrameIsKeyFrame = true;
        this.trigger("reset");
      };
    };
    VideoSegmentStream.prototype = new Stream();
    module.exports = VideoSegmentStream;
  }
});

// node_modules/mux.js/es/partial/transmuxer.js
var require_transmuxer3 = __commonJS({
  "node_modules/mux.js/es/partial/transmuxer.js"(exports, module) {
    var Stream = require_stream();
    var m2ts = require_m2ts();
    var codecs = require_codecs();
    var AudioSegmentStream = require_audio_segment_stream();
    var VideoSegmentStream = require_video_segment_stream();
    var trackInfo2 = require_track_decode_info();
    var isLikelyAacData = require_utils().isLikelyAacData;
    var AdtsStream = require_adts();
    var AacStream = require_aac();
    var clock = require_clock();
    var createPipeline = function createPipeline2(object) {
      object.prototype = new Stream();
      object.prototype.init.call(object);
      return object;
    };
    var tsPipeline = function tsPipeline2(options) {
      var pipeline = {
        type: "ts",
        tracks: {
          audio: null,
          video: null
        },
        packet: new m2ts.TransportPacketStream(),
        parse: new m2ts.TransportParseStream(),
        elementary: new m2ts.ElementaryStream(),
        timestampRollover: new m2ts.TimestampRolloverStream(),
        adts: new codecs.Adts(),
        h264: new codecs.h264.H264Stream(),
        captionStream: new m2ts.CaptionStream(options),
        metadataStream: new m2ts.MetadataStream()
      };
      pipeline.headOfPipeline = pipeline.packet;
      pipeline.packet.pipe(pipeline.parse).pipe(pipeline.elementary).pipe(pipeline.timestampRollover);
      pipeline.timestampRollover.pipe(pipeline.h264);
      pipeline.h264.pipe(pipeline.captionStream);
      pipeline.timestampRollover.pipe(pipeline.metadataStream);
      pipeline.timestampRollover.pipe(pipeline.adts);
      pipeline.elementary.on("data", function(data) {
        if (data.type !== "metadata") {
          return;
        }
        for (var i = 0; i < data.tracks.length; i++) {
          if (!pipeline.tracks[data.tracks[i].type]) {
            pipeline.tracks[data.tracks[i].type] = data.tracks[i];
            pipeline.tracks[data.tracks[i].type].timelineStartInfo.baseMediaDecodeTime = options.baseMediaDecodeTime;
          }
        }
        if (pipeline.tracks.video && !pipeline.videoSegmentStream) {
          pipeline.videoSegmentStream = new VideoSegmentStream(pipeline.tracks.video, options);
          pipeline.videoSegmentStream.on("timelineStartInfo", function(timelineStartInfo) {
            if (pipeline.tracks.audio && !options.keepOriginalTimestamps) {
              pipeline.audioSegmentStream.setEarliestDts(timelineStartInfo.dts - options.baseMediaDecodeTime);
            }
          });
          pipeline.videoSegmentStream.on("timingInfo", pipeline.trigger.bind(pipeline, "videoTimingInfo"));
          pipeline.videoSegmentStream.on("data", function(data2) {
            pipeline.trigger("data", {
              type: "video",
              data: data2
            });
          });
          pipeline.videoSegmentStream.on("done", pipeline.trigger.bind(pipeline, "done"));
          pipeline.videoSegmentStream.on("partialdone", pipeline.trigger.bind(pipeline, "partialdone"));
          pipeline.videoSegmentStream.on("endedtimeline", pipeline.trigger.bind(pipeline, "endedtimeline"));
          pipeline.h264.pipe(pipeline.videoSegmentStream);
        }
        if (pipeline.tracks.audio && !pipeline.audioSegmentStream) {
          pipeline.audioSegmentStream = new AudioSegmentStream(pipeline.tracks.audio, options);
          pipeline.audioSegmentStream.on("data", function(data2) {
            pipeline.trigger("data", {
              type: "audio",
              data: data2
            });
          });
          pipeline.audioSegmentStream.on("done", pipeline.trigger.bind(pipeline, "done"));
          pipeline.audioSegmentStream.on("partialdone", pipeline.trigger.bind(pipeline, "partialdone"));
          pipeline.audioSegmentStream.on("endedtimeline", pipeline.trigger.bind(pipeline, "endedtimeline"));
          pipeline.audioSegmentStream.on("timingInfo", pipeline.trigger.bind(pipeline, "audioTimingInfo"));
          pipeline.adts.pipe(pipeline.audioSegmentStream);
        }
        pipeline.trigger("trackinfo", {
          hasAudio: !!pipeline.tracks.audio,
          hasVideo: !!pipeline.tracks.video
        });
      });
      pipeline.captionStream.on("data", function(caption) {
        var timelineStartPts;
        if (pipeline.tracks.video) {
          timelineStartPts = pipeline.tracks.video.timelineStartInfo.pts || 0;
        } else {
          timelineStartPts = 0;
        }
        caption.startTime = clock.metadataTsToSeconds(caption.startPts, timelineStartPts, options.keepOriginalTimestamps);
        caption.endTime = clock.metadataTsToSeconds(caption.endPts, timelineStartPts, options.keepOriginalTimestamps);
        pipeline.trigger("caption", caption);
      });
      pipeline = createPipeline(pipeline);
      pipeline.metadataStream.on("data", pipeline.trigger.bind(pipeline, "id3Frame"));
      return pipeline;
    };
    var aacPipeline = function aacPipeline2(options) {
      var pipeline = {
        type: "aac",
        tracks: {
          audio: null
        },
        metadataStream: new m2ts.MetadataStream(),
        aacStream: new AacStream(),
        audioRollover: new m2ts.TimestampRolloverStream("audio"),
        timedMetadataRollover: new m2ts.TimestampRolloverStream("timed-metadata"),
        adtsStream: new AdtsStream(true)
      };
      pipeline.headOfPipeline = pipeline.aacStream;
      pipeline.aacStream.pipe(pipeline.audioRollover).pipe(pipeline.adtsStream);
      pipeline.aacStream.pipe(pipeline.timedMetadataRollover).pipe(pipeline.metadataStream);
      pipeline.metadataStream.on("timestamp", function(frame) {
        pipeline.aacStream.setTimestamp(frame.timeStamp);
      });
      pipeline.aacStream.on("data", function(data) {
        if (data.type !== "timed-metadata" && data.type !== "audio" || pipeline.audioSegmentStream) {
          return;
        }
        pipeline.tracks.audio = pipeline.tracks.audio || {
          timelineStartInfo: {
            baseMediaDecodeTime: options.baseMediaDecodeTime
          },
          codec: "adts",
          type: "audio"
        };
        pipeline.audioSegmentStream = new AudioSegmentStream(pipeline.tracks.audio, options);
        pipeline.audioSegmentStream.on("data", function(data2) {
          pipeline.trigger("data", {
            type: "audio",
            data: data2
          });
        });
        pipeline.audioSegmentStream.on("partialdone", pipeline.trigger.bind(pipeline, "partialdone"));
        pipeline.audioSegmentStream.on("done", pipeline.trigger.bind(pipeline, "done"));
        pipeline.audioSegmentStream.on("endedtimeline", pipeline.trigger.bind(pipeline, "endedtimeline"));
        pipeline.audioSegmentStream.on("timingInfo", pipeline.trigger.bind(pipeline, "audioTimingInfo"));
        pipeline.adtsStream.pipe(pipeline.audioSegmentStream);
        pipeline.trigger("trackinfo", {
          hasAudio: !!pipeline.tracks.audio,
          hasVideo: !!pipeline.tracks.video
        });
      });
      pipeline = createPipeline(pipeline);
      pipeline.metadataStream.on("data", pipeline.trigger.bind(pipeline, "id3Frame"));
      return pipeline;
    };
    var setupPipelineListeners = function setupPipelineListeners2(pipeline, transmuxer2) {
      pipeline.on("data", transmuxer2.trigger.bind(transmuxer2, "data"));
      pipeline.on("done", transmuxer2.trigger.bind(transmuxer2, "done"));
      pipeline.on("partialdone", transmuxer2.trigger.bind(transmuxer2, "partialdone"));
      pipeline.on("endedtimeline", transmuxer2.trigger.bind(transmuxer2, "endedtimeline"));
      pipeline.on("audioTimingInfo", transmuxer2.trigger.bind(transmuxer2, "audioTimingInfo"));
      pipeline.on("videoTimingInfo", transmuxer2.trigger.bind(transmuxer2, "videoTimingInfo"));
      pipeline.on("trackinfo", transmuxer2.trigger.bind(transmuxer2, "trackinfo"));
      pipeline.on("id3Frame", function(event) {
        event.dispatchType = pipeline.metadataStream.dispatchType;
        event.cueTime = clock.videoTsToSeconds(event.pts);
        transmuxer2.trigger("id3Frame", event);
      });
      pipeline.on("caption", function(event) {
        transmuxer2.trigger("caption", event);
      });
    };
    var Transmuxer = function Transmuxer2(options) {
      var pipeline = null, hasFlushed = true;
      options = options || {};
      Transmuxer2.prototype.init.call(this);
      options.baseMediaDecodeTime = options.baseMediaDecodeTime || 0;
      this.push = function(bytes) {
        if (hasFlushed) {
          var isAac = isLikelyAacData(bytes);
          if (isAac && (!pipeline || pipeline.type !== "aac")) {
            pipeline = aacPipeline(options);
            setupPipelineListeners(pipeline, this);
          } else if (!isAac && (!pipeline || pipeline.type !== "ts")) {
            pipeline = tsPipeline(options);
            setupPipelineListeners(pipeline, this);
          }
          hasFlushed = false;
        }
        pipeline.headOfPipeline.push(bytes);
      };
      this.flush = function() {
        if (!pipeline) {
          return;
        }
        hasFlushed = true;
        pipeline.headOfPipeline.flush();
      };
      this.partialFlush = function() {
        if (!pipeline) {
          return;
        }
        pipeline.headOfPipeline.partialFlush();
      };
      this.endTimeline = function() {
        if (!pipeline) {
          return;
        }
        pipeline.headOfPipeline.endTimeline();
      };
      this.reset = function() {
        if (!pipeline) {
          return;
        }
        pipeline.headOfPipeline.reset();
      };
      this.setBaseMediaDecodeTime = function(baseMediaDecodeTime) {
        if (!options.keepOriginalTimestamps) {
          options.baseMediaDecodeTime = baseMediaDecodeTime;
        }
        if (!pipeline) {
          return;
        }
        if (pipeline.tracks.audio) {
          pipeline.tracks.audio.timelineStartInfo.dts = void 0;
          pipeline.tracks.audio.timelineStartInfo.pts = void 0;
          trackInfo2.clearDtsInfo(pipeline.tracks.audio);
          if (pipeline.audioRollover) {
            pipeline.audioRollover.discontinuity();
          }
        }
        if (pipeline.tracks.video) {
          if (pipeline.videoSegmentStream) {
            pipeline.videoSegmentStream.gopCache_ = [];
          }
          pipeline.tracks.video.timelineStartInfo.dts = void 0;
          pipeline.tracks.video.timelineStartInfo.pts = void 0;
          trackInfo2.clearDtsInfo(pipeline.tracks.video);
        }
        if (pipeline.timestampRollover) {
          pipeline.timestampRollover.discontinuity();
        }
      };
      this.setRemux = function(val) {
        options.remux = val;
        if (pipeline && pipeline.coalesceStream) {
          pipeline.coalesceStream.setRemux(val);
        }
      };
      this.setAudioAppendStart = function(audioAppendStart) {
        if (!pipeline || !pipeline.tracks.audio || !pipeline.audioSegmentStream) {
          return;
        }
        pipeline.audioSegmentStream.setAudioAppendStart(audioAppendStart);
      };
      this.alignGopsWith = function(gopsToAlignWith) {
        return;
      };
    };
    Transmuxer.prototype = new Stream();
    module.exports = Transmuxer;
  }
});

// node_modules/mux.js/es/partial/index.js
var require_partial = __commonJS({
  "node_modules/mux.js/es/partial/index.js"(exports, module) {
    module.exports = {
      Transmuxer: require_transmuxer3()
    };
  }
});

// node_modules/mux.js/es/tools/flv-inspector.js
var require_flv_inspector = __commonJS({
  "node_modules/mux.js/es/tools/flv-inspector.js"(exports, module) {
    "use strict";
    var tagTypes = {
      8: "audio",
      9: "video",
      18: "metadata"
    };
    var hex = function hex2(val) {
      return "0x" + ("00" + val.toString(16)).slice(-2).toUpperCase();
    };
    var hexStringList = function hexStringList2(data) {
      var arr = [], i;
      while (data.byteLength > 0) {
        i = 0;
        arr.push(hex(data[i++]));
        data = data.subarray(i);
      }
      return arr.join(" ");
    };
    var parseAVCTag = function parseAVCTag2(tag, obj) {
      var avcPacketTypes = ["AVC Sequence Header", "AVC NALU", "AVC End-of-Sequence"], compositionTime = tag[1] & parseInt("01111111", 2) << 16 | tag[2] << 8 | tag[3];
      obj = obj || {};
      obj.avcPacketType = avcPacketTypes[tag[0]];
      obj.CompositionTime = tag[1] & parseInt("10000000", 2) ? -compositionTime : compositionTime;
      if (tag[0] === 1) {
        obj.nalUnitTypeRaw = hexStringList(tag.subarray(4, 100));
      } else {
        obj.data = hexStringList(tag.subarray(4));
      }
      return obj;
    };
    var parseVideoTag = function parseVideoTag2(tag, obj) {
      var frameTypes = ["Unknown", "Keyframe (for AVC, a seekable frame)", "Inter frame (for AVC, a nonseekable frame)", "Disposable inter frame (H.263 only)", "Generated keyframe (reserved for server use only)", "Video info/command frame"], codecID = tag[0] & parseInt("00001111", 2);
      obj = obj || {};
      obj.frameType = frameTypes[(tag[0] & parseInt("11110000", 2)) >>> 4];
      obj.codecID = codecID;
      if (codecID === 7) {
        return parseAVCTag(tag.subarray(1), obj);
      }
      return obj;
    };
    var parseAACTag = function parseAACTag2(tag, obj) {
      var packetTypes = ["AAC Sequence Header", "AAC Raw"];
      obj = obj || {};
      obj.aacPacketType = packetTypes[tag[0]];
      obj.data = hexStringList(tag.subarray(1));
      return obj;
    };
    var parseAudioTag = function parseAudioTag2(tag, obj) {
      var formatTable = ["Linear PCM, platform endian", "ADPCM", "MP3", "Linear PCM, little endian", "Nellymoser 16-kHz mono", "Nellymoser 8-kHz mono", "Nellymoser", "G.711 A-law logarithmic PCM", "G.711 mu-law logarithmic PCM", "reserved", "AAC", "Speex", "MP3 8-Khz", "Device-specific sound"], samplingRateTable = ["5.5-kHz", "11-kHz", "22-kHz", "44-kHz"], soundFormat = (tag[0] & parseInt("11110000", 2)) >>> 4;
      obj = obj || {};
      obj.soundFormat = formatTable[soundFormat];
      obj.soundRate = samplingRateTable[(tag[0] & parseInt("00001100", 2)) >>> 2];
      obj.soundSize = (tag[0] & parseInt("00000010", 2)) >>> 1 ? "16-bit" : "8-bit";
      obj.soundType = tag[0] & parseInt("00000001", 2) ? "Stereo" : "Mono";
      if (soundFormat === 10) {
        return parseAACTag(tag.subarray(1), obj);
      }
      return obj;
    };
    var parseGenericTag = function parseGenericTag2(tag) {
      return {
        tagType: tagTypes[tag[0]],
        dataSize: tag[1] << 16 | tag[2] << 8 | tag[3],
        timestamp: tag[7] << 24 | tag[4] << 16 | tag[5] << 8 | tag[6],
        streamID: tag[8] << 16 | tag[9] << 8 | tag[10]
      };
    };
    var inspectFlvTag = function inspectFlvTag2(tag) {
      var header = parseGenericTag(tag);
      switch (tag[0]) {
        case 8:
          parseAudioTag(tag.subarray(11), header);
          break;
        case 9:
          parseVideoTag(tag.subarray(11), header);
          break;
        case 18:
      }
      return header;
    };
    var inspectFlv = function inspectFlv2(bytes) {
      var i = 9, dataSize, parsedResults = [], tag;
      i += 4;
      while (i < bytes.byteLength) {
        dataSize = bytes[i + 1] << 16;
        dataSize |= bytes[i + 2] << 8;
        dataSize |= bytes[i + 3];
        dataSize += 11;
        tag = bytes.subarray(i, i + dataSize);
        parsedResults.push(inspectFlvTag(tag));
        i += dataSize + 4;
      }
      return parsedResults;
    };
    var textifyFlv = function textifyFlv2(flvTagArray) {
      return JSON.stringify(flvTagArray, null, 2);
    };
    module.exports = {
      inspectTag: inspectFlvTag,
      inspect: inspectFlv,
      textify: textifyFlv
    };
  }
});

// node_modules/mux.js/es/m2ts/probe.js
var require_probe2 = __commonJS({
  "node_modules/mux.js/es/m2ts/probe.js"(exports, module) {
    "use strict";
    var StreamTypes = require_stream_types();
    var parsePid = function parsePid2(packet) {
      var pid = packet[1] & 31;
      pid <<= 8;
      pid |= packet[2];
      return pid;
    };
    var parsePayloadUnitStartIndicator = function parsePayloadUnitStartIndicator2(packet) {
      return !!(packet[1] & 64);
    };
    var parseAdaptionField = function parseAdaptionField2(packet) {
      var offset = 0;
      if ((packet[3] & 48) >>> 4 > 1) {
        offset += packet[4] + 1;
      }
      return offset;
    };
    var parseType = function parseType2(packet, pmtPid) {
      var pid = parsePid(packet);
      if (pid === 0) {
        return "pat";
      } else if (pid === pmtPid) {
        return "pmt";
      } else if (pmtPid) {
        return "pes";
      }
      return null;
    };
    var parsePat = function parsePat2(packet) {
      var pusi = parsePayloadUnitStartIndicator(packet);
      var offset = 4 + parseAdaptionField(packet);
      if (pusi) {
        offset += packet[offset] + 1;
      }
      return (packet[offset + 10] & 31) << 8 | packet[offset + 11];
    };
    var parsePmt = function parsePmt2(packet) {
      var programMapTable = {};
      var pusi = parsePayloadUnitStartIndicator(packet);
      var payloadOffset = 4 + parseAdaptionField(packet);
      if (pusi) {
        payloadOffset += packet[payloadOffset] + 1;
      }
      if (!(packet[payloadOffset + 5] & 1)) {
        return;
      }
      var sectionLength, tableEnd, programInfoLength;
      sectionLength = (packet[payloadOffset + 1] & 15) << 8 | packet[payloadOffset + 2];
      tableEnd = 3 + sectionLength - 4;
      programInfoLength = (packet[payloadOffset + 10] & 15) << 8 | packet[payloadOffset + 11];
      var offset = 12 + programInfoLength;
      while (offset < tableEnd) {
        var i = payloadOffset + offset;
        programMapTable[(packet[i + 1] & 31) << 8 | packet[i + 2]] = packet[i];
        offset += ((packet[i + 3] & 15) << 8 | packet[i + 4]) + 5;
      }
      return programMapTable;
    };
    var parsePesType = function parsePesType2(packet, programMapTable) {
      var pid = parsePid(packet);
      var type = programMapTable[pid];
      switch (type) {
        case StreamTypes.H264_STREAM_TYPE:
          return "video";
        case StreamTypes.ADTS_STREAM_TYPE:
          return "audio";
        case StreamTypes.METADATA_STREAM_TYPE:
          return "timed-metadata";
        default:
          return null;
      }
    };
    var parsePesTime = function parsePesTime2(packet) {
      var pusi = parsePayloadUnitStartIndicator(packet);
      if (!pusi) {
        return null;
      }
      var offset = 4 + parseAdaptionField(packet);
      if (offset >= packet.byteLength) {
        return null;
      }
      var pes = null;
      var ptsDtsFlags;
      ptsDtsFlags = packet[offset + 7];
      if (ptsDtsFlags & 192) {
        pes = {};
        pes.pts = (packet[offset + 9] & 14) << 27 | (packet[offset + 10] & 255) << 20 | (packet[offset + 11] & 254) << 12 | (packet[offset + 12] & 255) << 5 | (packet[offset + 13] & 254) >>> 3;
        pes.pts *= 4;
        pes.pts += (packet[offset + 13] & 6) >>> 1;
        pes.dts = pes.pts;
        if (ptsDtsFlags & 64) {
          pes.dts = (packet[offset + 14] & 14) << 27 | (packet[offset + 15] & 255) << 20 | (packet[offset + 16] & 254) << 12 | (packet[offset + 17] & 255) << 5 | (packet[offset + 18] & 254) >>> 3;
          pes.dts *= 4;
          pes.dts += (packet[offset + 18] & 6) >>> 1;
        }
      }
      return pes;
    };
    var parseNalUnitType = function parseNalUnitType2(type) {
      switch (type) {
        case 5:
          return "slice_layer_without_partitioning_rbsp_idr";
        case 6:
          return "sei_rbsp";
        case 7:
          return "seq_parameter_set_rbsp";
        case 8:
          return "pic_parameter_set_rbsp";
        case 9:
          return "access_unit_delimiter_rbsp";
        default:
          return null;
      }
    };
    var videoPacketContainsKeyFrame = function videoPacketContainsKeyFrame2(packet) {
      var offset = 4 + parseAdaptionField(packet);
      var frameBuffer = packet.subarray(offset);
      var frameI = 0;
      var frameSyncPoint = 0;
      var foundKeyFrame = false;
      var nalType;
      for (; frameSyncPoint < frameBuffer.byteLength - 3; frameSyncPoint++) {
        if (frameBuffer[frameSyncPoint + 2] === 1) {
          frameI = frameSyncPoint + 5;
          break;
        }
      }
      while (frameI < frameBuffer.byteLength) {
        switch (frameBuffer[frameI]) {
          case 0:
            if (frameBuffer[frameI - 1] !== 0) {
              frameI += 2;
              break;
            } else if (frameBuffer[frameI - 2] !== 0) {
              frameI++;
              break;
            }
            if (frameSyncPoint + 3 !== frameI - 2) {
              nalType = parseNalUnitType(frameBuffer[frameSyncPoint + 3] & 31);
              if (nalType === "slice_layer_without_partitioning_rbsp_idr") {
                foundKeyFrame = true;
              }
            }
            do {
              frameI++;
            } while (frameBuffer[frameI] !== 1 && frameI < frameBuffer.length);
            frameSyncPoint = frameI - 2;
            frameI += 3;
            break;
          case 1:
            if (frameBuffer[frameI - 1] !== 0 || frameBuffer[frameI - 2] !== 0) {
              frameI += 3;
              break;
            }
            nalType = parseNalUnitType(frameBuffer[frameSyncPoint + 3] & 31);
            if (nalType === "slice_layer_without_partitioning_rbsp_idr") {
              foundKeyFrame = true;
            }
            frameSyncPoint = frameI - 2;
            frameI += 3;
            break;
          default:
            frameI += 3;
            break;
        }
      }
      frameBuffer = frameBuffer.subarray(frameSyncPoint);
      frameI -= frameSyncPoint;
      frameSyncPoint = 0;
      if (frameBuffer && frameBuffer.byteLength > 3) {
        nalType = parseNalUnitType(frameBuffer[frameSyncPoint + 3] & 31);
        if (nalType === "slice_layer_without_partitioning_rbsp_idr") {
          foundKeyFrame = true;
        }
      }
      return foundKeyFrame;
    };
    module.exports = {
      parseType,
      parsePat,
      parsePmt,
      parsePayloadUnitStartIndicator,
      parsePesType,
      parsePesTime,
      videoPacketContainsKeyFrame
    };
  }
});

// node_modules/mux.js/es/tools/ts-inspector.js
var require_ts_inspector = __commonJS({
  "node_modules/mux.js/es/tools/ts-inspector.js"(exports, module) {
    "use strict";
    var StreamTypes = require_stream_types();
    var handleRollover = require_timestamp_rollover_stream().handleRollover;
    var probe = {};
    probe.ts = require_probe2();
    probe.aac = require_utils();
    var ONE_SECOND_IN_TS = require_clock().ONE_SECOND_IN_TS;
    var MP2T_PACKET_LENGTH = 188;
    var SYNC_BYTE = 71;
    var parsePsi_ = function parsePsi_2(bytes, pmt) {
      var startIndex = 0, endIndex = MP2T_PACKET_LENGTH, packet, type;
      while (endIndex < bytes.byteLength) {
        if (bytes[startIndex] === SYNC_BYTE && bytes[endIndex] === SYNC_BYTE) {
          packet = bytes.subarray(startIndex, endIndex);
          type = probe.ts.parseType(packet, pmt.pid);
          switch (type) {
            case "pat":
              pmt.pid = probe.ts.parsePat(packet);
              break;
            case "pmt":
              var table = probe.ts.parsePmt(packet);
              pmt.table = pmt.table || {};
              Object.keys(table).forEach(function(key) {
                pmt.table[key] = table[key];
              });
              break;
            default:
              break;
          }
          startIndex += MP2T_PACKET_LENGTH;
          endIndex += MP2T_PACKET_LENGTH;
          continue;
        }
        startIndex++;
        endIndex++;
      }
    };
    var parseAudioPes_ = function parseAudioPes_2(bytes, pmt, result) {
      var startIndex = 0, endIndex = MP2T_PACKET_LENGTH, packet, type, pesType, pusi, parsed;
      var endLoop = false;
      while (endIndex <= bytes.byteLength) {
        if (bytes[startIndex] === SYNC_BYTE && (bytes[endIndex] === SYNC_BYTE || endIndex === bytes.byteLength)) {
          packet = bytes.subarray(startIndex, endIndex);
          type = probe.ts.parseType(packet, pmt.pid);
          switch (type) {
            case "pes":
              pesType = probe.ts.parsePesType(packet, pmt.table);
              pusi = probe.ts.parsePayloadUnitStartIndicator(packet);
              if (pesType === "audio" && pusi) {
                parsed = probe.ts.parsePesTime(packet);
                if (parsed) {
                  parsed.type = "audio";
                  result.audio.push(parsed);
                  endLoop = true;
                }
              }
              break;
            default:
              break;
          }
          if (endLoop) {
            break;
          }
          startIndex += MP2T_PACKET_LENGTH;
          endIndex += MP2T_PACKET_LENGTH;
          continue;
        }
        startIndex++;
        endIndex++;
      }
      endIndex = bytes.byteLength;
      startIndex = endIndex - MP2T_PACKET_LENGTH;
      endLoop = false;
      while (startIndex >= 0) {
        if (bytes[startIndex] === SYNC_BYTE && (bytes[endIndex] === SYNC_BYTE || endIndex === bytes.byteLength)) {
          packet = bytes.subarray(startIndex, endIndex);
          type = probe.ts.parseType(packet, pmt.pid);
          switch (type) {
            case "pes":
              pesType = probe.ts.parsePesType(packet, pmt.table);
              pusi = probe.ts.parsePayloadUnitStartIndicator(packet);
              if (pesType === "audio" && pusi) {
                parsed = probe.ts.parsePesTime(packet);
                if (parsed) {
                  parsed.type = "audio";
                  result.audio.push(parsed);
                  endLoop = true;
                }
              }
              break;
            default:
              break;
          }
          if (endLoop) {
            break;
          }
          startIndex -= MP2T_PACKET_LENGTH;
          endIndex -= MP2T_PACKET_LENGTH;
          continue;
        }
        startIndex--;
        endIndex--;
      }
    };
    var parseVideoPes_ = function parseVideoPes_2(bytes, pmt, result) {
      var startIndex = 0, endIndex = MP2T_PACKET_LENGTH, packet, type, pesType, pusi, parsed, frame, i, pes;
      var endLoop = false;
      var currentFrame = {
        data: [],
        size: 0
      };
      while (endIndex < bytes.byteLength) {
        if (bytes[startIndex] === SYNC_BYTE && bytes[endIndex] === SYNC_BYTE) {
          packet = bytes.subarray(startIndex, endIndex);
          type = probe.ts.parseType(packet, pmt.pid);
          switch (type) {
            case "pes":
              pesType = probe.ts.parsePesType(packet, pmt.table);
              pusi = probe.ts.parsePayloadUnitStartIndicator(packet);
              if (pesType === "video") {
                if (pusi && !endLoop) {
                  parsed = probe.ts.parsePesTime(packet);
                  if (parsed) {
                    parsed.type = "video";
                    result.video.push(parsed);
                    endLoop = true;
                  }
                }
                if (!result.firstKeyFrame) {
                  if (pusi) {
                    if (currentFrame.size !== 0) {
                      frame = new Uint8Array(currentFrame.size);
                      i = 0;
                      while (currentFrame.data.length) {
                        pes = currentFrame.data.shift();
                        frame.set(pes, i);
                        i += pes.byteLength;
                      }
                      if (probe.ts.videoPacketContainsKeyFrame(frame)) {
                        var firstKeyFrame = probe.ts.parsePesTime(frame);
                        if (firstKeyFrame) {
                          result.firstKeyFrame = firstKeyFrame;
                          result.firstKeyFrame.type = "video";
                        } else {
                          console.warn("Failed to extract PTS/DTS from PES at first keyframe. This could be an unusual TS segment, or else mux.js did not parse your TS segment correctly. If you know your TS segments do contain PTS/DTS on keyframes please file a bug report! You can try ffprobe to double check for yourself.");
                        }
                      }
                      currentFrame.size = 0;
                    }
                  }
                  currentFrame.data.push(packet);
                  currentFrame.size += packet.byteLength;
                }
              }
              break;
            default:
              break;
          }
          if (endLoop && result.firstKeyFrame) {
            break;
          }
          startIndex += MP2T_PACKET_LENGTH;
          endIndex += MP2T_PACKET_LENGTH;
          continue;
        }
        startIndex++;
        endIndex++;
      }
      endIndex = bytes.byteLength;
      startIndex = endIndex - MP2T_PACKET_LENGTH;
      endLoop = false;
      while (startIndex >= 0) {
        if (bytes[startIndex] === SYNC_BYTE && bytes[endIndex] === SYNC_BYTE) {
          packet = bytes.subarray(startIndex, endIndex);
          type = probe.ts.parseType(packet, pmt.pid);
          switch (type) {
            case "pes":
              pesType = probe.ts.parsePesType(packet, pmt.table);
              pusi = probe.ts.parsePayloadUnitStartIndicator(packet);
              if (pesType === "video" && pusi) {
                parsed = probe.ts.parsePesTime(packet);
                if (parsed) {
                  parsed.type = "video";
                  result.video.push(parsed);
                  endLoop = true;
                }
              }
              break;
            default:
              break;
          }
          if (endLoop) {
            break;
          }
          startIndex -= MP2T_PACKET_LENGTH;
          endIndex -= MP2T_PACKET_LENGTH;
          continue;
        }
        startIndex--;
        endIndex--;
      }
    };
    var adjustTimestamp_ = function adjustTimestamp_2(segmentInfo, baseTimestamp) {
      if (segmentInfo.audio && segmentInfo.audio.length) {
        var audioBaseTimestamp = baseTimestamp;
        if (typeof audioBaseTimestamp === "undefined" || isNaN(audioBaseTimestamp)) {
          audioBaseTimestamp = segmentInfo.audio[0].dts;
        }
        segmentInfo.audio.forEach(function(info) {
          info.dts = handleRollover(info.dts, audioBaseTimestamp);
          info.pts = handleRollover(info.pts, audioBaseTimestamp);
          info.dtsTime = info.dts / ONE_SECOND_IN_TS;
          info.ptsTime = info.pts / ONE_SECOND_IN_TS;
        });
      }
      if (segmentInfo.video && segmentInfo.video.length) {
        var videoBaseTimestamp = baseTimestamp;
        if (typeof videoBaseTimestamp === "undefined" || isNaN(videoBaseTimestamp)) {
          videoBaseTimestamp = segmentInfo.video[0].dts;
        }
        segmentInfo.video.forEach(function(info) {
          info.dts = handleRollover(info.dts, videoBaseTimestamp);
          info.pts = handleRollover(info.pts, videoBaseTimestamp);
          info.dtsTime = info.dts / ONE_SECOND_IN_TS;
          info.ptsTime = info.pts / ONE_SECOND_IN_TS;
        });
        if (segmentInfo.firstKeyFrame) {
          var frame = segmentInfo.firstKeyFrame;
          frame.dts = handleRollover(frame.dts, videoBaseTimestamp);
          frame.pts = handleRollover(frame.pts, videoBaseTimestamp);
          frame.dtsTime = frame.dts / ONE_SECOND_IN_TS;
          frame.ptsTime = frame.pts / ONE_SECOND_IN_TS;
        }
      }
    };
    var inspectAac_ = function inspectAac_2(bytes) {
      var endLoop = false, audioCount = 0, sampleRate = null, timestamp = null, frameSize = 0, byteIndex = 0, packet;
      while (bytes.length - byteIndex >= 3) {
        var type = probe.aac.parseType(bytes, byteIndex);
        switch (type) {
          case "timed-metadata":
            if (bytes.length - byteIndex < 10) {
              endLoop = true;
              break;
            }
            frameSize = probe.aac.parseId3TagSize(bytes, byteIndex);
            if (frameSize > bytes.length) {
              endLoop = true;
              break;
            }
            if (timestamp === null) {
              packet = bytes.subarray(byteIndex, byteIndex + frameSize);
              timestamp = probe.aac.parseAacTimestamp(packet);
            }
            byteIndex += frameSize;
            break;
          case "audio":
            if (bytes.length - byteIndex < 7) {
              endLoop = true;
              break;
            }
            frameSize = probe.aac.parseAdtsSize(bytes, byteIndex);
            if (frameSize > bytes.length) {
              endLoop = true;
              break;
            }
            if (sampleRate === null) {
              packet = bytes.subarray(byteIndex, byteIndex + frameSize);
              sampleRate = probe.aac.parseSampleRate(packet);
            }
            audioCount++;
            byteIndex += frameSize;
            break;
          default:
            byteIndex++;
            break;
        }
        if (endLoop) {
          return null;
        }
      }
      if (sampleRate === null || timestamp === null) {
        return null;
      }
      var audioTimescale = ONE_SECOND_IN_TS / sampleRate;
      var result = {
        audio: [{
          type: "audio",
          dts: timestamp,
          pts: timestamp
        }, {
          type: "audio",
          dts: timestamp + audioCount * 1024 * audioTimescale,
          pts: timestamp + audioCount * 1024 * audioTimescale
        }]
      };
      return result;
    };
    var inspectTs_ = function inspectTs_2(bytes) {
      var pmt = {
        pid: null,
        table: null
      };
      var result = {};
      parsePsi_(bytes, pmt);
      for (var pid in pmt.table) {
        if (pmt.table.hasOwnProperty(pid)) {
          var type = pmt.table[pid];
          switch (type) {
            case StreamTypes.H264_STREAM_TYPE:
              result.video = [];
              parseVideoPes_(bytes, pmt, result);
              if (result.video.length === 0) {
                delete result.video;
              }
              break;
            case StreamTypes.ADTS_STREAM_TYPE:
              result.audio = [];
              parseAudioPes_(bytes, pmt, result);
              if (result.audio.length === 0) {
                delete result.audio;
              }
              break;
            default:
              break;
          }
        }
      }
      return result;
    };
    var inspect = function inspect2(bytes, baseTimestamp) {
      var isAacData = probe.aac.isLikelyAacData(bytes);
      var result;
      if (isAacData) {
        result = inspectAac_(bytes);
      } else {
        result = inspectTs_(bytes);
      }
      if (!result || !result.audio && !result.video) {
        return null;
      }
      adjustTimestamp_(result, baseTimestamp);
      return result;
    };
    module.exports = {
      inspect,
      parseAudioPes_
    };
  }
});

// node_modules/mux.js/es/index.js
var require_es = __commonJS({
  "node_modules/mux.js/es/index.js"(exports, module) {
    "use strict";
    var muxjs2 = {
      codecs: require_codecs(),
      mp4: require_mp4(),
      flv: require_flv(),
      mp2t: require_m2ts2(),
      partial: require_partial()
    };
    muxjs2.mp4.tools = require_mp4_inspector();
    muxjs2.flv.tools = require_flv_inspector();
    muxjs2.mp2t.tools = require_ts_inspector();
    module.exports = muxjs2;
  }
});

// remux_worker.js
var import_mux = __toESM(require_es());
var MAX_SEGMENT_BYTES = 64 * 1024 * 1024;
var OUTPUT_BATCH_END = 4294967295;
var OUTPUT_BATCH_REJECTED = 4294967294;
async function writeAll(writer, data) {
  let offset = 0;
  while (offset < data.length) {
    const count = await writer.write(data.subarray(offset));
    if (!count || count < 0) {
      throw new Error("stdout write failed");
    }
    offset += count;
  }
}
async function readExact(length) {
  const out = new Uint8Array(length);
  let offset = 0;
  while (offset < length) {
    const count = await Deno.stdin.read(out.subarray(offset));
    if (count === null) {
      if (offset === 0) return null;
      throw new Error("unexpected EOF inside input frame");
    }
    offset += count;
  }
  return out;
}
function u32le(value) {
  const out = new Uint8Array(4);
  new DataView(out.buffer).setUint32(0, value >>> 0, true);
  return out;
}
function equalBytes(a, b) {
  if (!a || !b || a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) {
    if (a[i] !== b[i]) return false;
  }
  return true;
}
function concatBytes(parts) {
  const size = parts.reduce((sum, part) => sum + part.length, 0);
  const out = new Uint8Array(size);
  let offset = 0;
  for (const part of parts) {
    out.set(part, offset);
    offset += part.length;
  }
  return out;
}
function readU32(data, offset) {
  if (offset < 0 || offset + 4 > data.length) return null;
  return new DataView(data.buffer, data.byteOffset + offset, 4).getUint32(0, false);
}
function readU64(data, offset) {
  if (offset < 0 || offset + 8 > data.length) return null;
  const view = new DataView(data.buffer, data.byteOffset + offset, 8);
  const value = view.getBigUint64(0, false);
  return value <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(value) : null;
}
function boxType(data, offset) {
  return String.fromCharCode(data[offset + 4], data[offset + 5], data[offset + 6], data[offset + 7]);
}
function boxesIn(data, start = 0, end = data.length) {
  const boxes = [];
  let offset = start;
  while (offset + 8 <= end) {
    const size32 = readU32(data, offset);
    const type = boxType(data, offset);
    let size = size32;
    let header = 8;
    if (size32 === 1) {
      const extended = readU64(data, offset + 8);
      if (extended === null) break;
      size = extended;
      header = 16;
    } else if (size32 === 0) {
      size = end - offset;
    }
    if (!Number.isFinite(size) || size < header || offset + size > end) break;
    boxes.push({ type, start: offset, end: offset + size, payload: offset + header, size });
    offset += size;
  }
  return boxes;
}
function childrenOf(data, parent, type) {
  return boxesIn(data, parent.payload, parent.end).filter((box) => !type || box.type === type);
}
function parseTrackMap(init) {
  const result = /* @__PURE__ */ new Map();
  const moov = boxesIn(init).find((box) => box.type === "moov");
  if (!moov) return result;
  for (const trak of childrenOf(init, moov, "trak")) {
    const tkhd = childrenOf(init, trak, "tkhd")[0];
    const mdia = childrenOf(init, trak, "mdia")[0];
    if (!tkhd || !mdia) continue;
    const mdiaChildren = childrenOf(init, mdia);
    const mdhd = mdiaChildren.find((box) => box.type === "mdhd");
    const hdlr = mdiaChildren.find((box) => box.type === "hdlr");
    if (!mdhd || !hdlr) continue;
    const tkhdVersion = init[tkhd.payload];
    const trackId = readU32(init, tkhd.payload + (tkhdVersion === 1 ? 20 : 12));
    const mdhdVersion = init[mdhd.payload];
    const timescale = readU32(init, mdhd.payload + (mdhdVersion === 1 ? 20 : 12));
    const handler = String.fromCharCode(
      init[hdlr.payload + 8],
      init[hdlr.payload + 9],
      init[hdlr.payload + 10],
      init[hdlr.payload + 11]
    );
    if (trackId && timescale) result.set(trackId, { trackId, timescale, handler });
  }
  return result;
}
function compatibleVideoOnlyInit(init) {
  const candidate = parseTrackMap(init);
  if (candidate.size !== 1 || trackMap.size < 2) return false;
  const [[trackId, track]] = candidate.entries();
  const original = trackMap.get(trackId);
  return Boolean(
    original && track.handler === "vide" && original.handler === "vide" && track.timescale === original.timescale
  );
}
function parseTfhd(data, box) {
  const p = box.payload;
  const vf = readU32(data, p);
  const flags = vf & 16777215;
  let cursor = p + 4;
  const trackId = readU32(data, cursor);
  cursor += 4;
  const skip = [[1, 8], [2, 4]];
  for (const [flag, count] of skip) if (flags & flag) cursor += count;
  let defaultDuration = null, defaultSize = null, defaultFlags = null;
  if (flags & 8) {
    defaultDuration = readU32(data, cursor);
    cursor += 4;
  }
  if (flags & 16) {
    defaultSize = readU32(data, cursor);
    cursor += 4;
  }
  if (flags & 32) {
    defaultFlags = readU32(data, cursor);
    cursor += 4;
  }
  return { trackId, defaultDuration, defaultSize, defaultFlags };
}
function parseTfdt(data, box) {
  const version = data[box.payload];
  return version === 1 ? readU64(data, box.payload + 4) : readU32(data, box.payload + 4);
}
function parseTrun(data, box, defaults) {
  const p = box.payload;
  const vf = readU32(data, p);
  const version = vf >>> 24 & 255;
  const flags = vf & 16777215;
  let cursor = p + 4;
  const count = readU32(data, cursor);
  cursor += 4;
  if (count === null || count > 2e6) throw new Error("invalid-trun-sample-count");
  if (flags & 1) cursor += 4;
  let firstSampleFlags = null;
  if (flags & 4) {
    firstSampleFlags = readU32(data, cursor);
    cursor += 4;
  }
  let totalDuration = 0, totalSize = 0, minDuration = null, maxDuration = null;
  let minCto = null, maxCto = null, keyframes = 0, nonSync = 0, flagsKnown = false;
  for (let i = 0; i < count; i++) {
    let duration = defaults.defaultDuration;
    let size = defaults.defaultSize;
    let sampleFlags = i === 0 && firstSampleFlags !== null ? firstSampleFlags : defaults.defaultFlags;
    let cto = 0;
    if (flags & 256) {
      duration = readU32(data, cursor);
      cursor += 4;
    }
    if (flags & 512) {
      size = readU32(data, cursor);
      cursor += 4;
    }
    if (flags & 1024) {
      sampleFlags = readU32(data, cursor);
      cursor += 4;
    }
    if (flags & 2048) {
      const raw = readU32(data, cursor);
      cursor += 4;
      cto = version === 1 && raw !== null && raw > 2147483647 ? raw - 4294967296 : raw ?? 0;
    }
    if (duration !== null) {
      totalDuration += duration;
      minDuration = minDuration === null ? duration : Math.min(minDuration, duration);
      maxDuration = maxDuration === null ? duration : Math.max(maxDuration, duration);
    }
    if (size !== null) totalSize += size;
    minCto = minCto === null ? cto : Math.min(minCto, cto);
    maxCto = maxCto === null ? cto : Math.max(maxCto, cto);
    if (sampleFlags !== null) {
      flagsKnown = true;
      if ((sampleFlags & 65536) === 0) keyframes++;
      else nonSync++;
    }
    if (cursor > box.end) throw new Error("trun-sample-table-exceeds-box");
  }
  return {
    sampleCount: count,
    totalDuration,
    totalSize,
    minDuration,
    maxDuration,
    minCto,
    maxCto,
    keyframes,
    nonSync,
    flagsKnown
  };
}
function inspectFragment(media, trackMap2, previousTrackEnd2) {
  const top = boxesIn(media);
  const moofs = top.filter((box) => box.type === "moof");
  const mdats = top.filter((box) => box.type === "mdat");
  const tracks = [];
  const issues = [];
  const forwardGaps = [];
  for (const moof of moofs) {
    for (const traf of childrenOf(media, moof, "traf")) {
      const children = childrenOf(media, traf);
      const tfhdBox = children.find((box) => box.type === "tfhd");
      const tfdtBox = children.find((box) => box.type === "tfdt");
      const truns = children.filter((box) => box.type === "trun");
      if (!tfhdBox || !tfdtBox || !truns.length) {
        issues.push("traf-missing-tfhd-tfdt-or-trun");
        continue;
      }
      const defaults = parseTfhd(media, tfhdBox);
      const info = trackMap2.get(defaults.trackId) || {
        trackId: defaults.trackId,
        timescale: 0,
        handler: "unknown"
      };
      const base = parseTfdt(media, tfdtBox);
      let totalSamples = 0, totalDuration = 0, totalSize = 0;
      let keyframes = 0, nonSync = 0, flagsKnown = false;
      let minDuration = null, maxDuration = null, minCto = null, maxCto = null;
      for (const trun of truns) {
        const stats = parseTrun(media, trun, defaults);
        totalSamples += stats.sampleCount;
        totalDuration += stats.totalDuration;
        totalSize += stats.totalSize;
        keyframes += stats.keyframes;
        nonSync += stats.nonSync;
        flagsKnown = flagsKnown || stats.flagsKnown;
        if (stats.minDuration !== null) minDuration = minDuration === null ? stats.minDuration : Math.min(minDuration, stats.minDuration);
        if (stats.maxDuration !== null) maxDuration = maxDuration === null ? stats.maxDuration : Math.max(maxDuration, stats.maxDuration);
        if (stats.minCto !== null) minCto = minCto === null ? stats.minCto : Math.min(minCto, stats.minCto);
        if (stats.maxCto !== null) maxCto = maxCto === null ? stats.maxCto : Math.max(maxCto, stats.maxCto);
      }
      const end = base === null ? null : base + totalDuration;
      const prior = previousTrackEnd2.get(defaults.trackId);
      let continuity = null;
      if (prior !== void 0 && base !== null && info.timescale) {
        const delta = base - prior;
        continuity = { deltaTicks: delta, deltaMs: Math.round(delta * 1e3 / info.timescale * 1e3) / 1e3 };
        if (delta / info.timescale > 0.2) {
          forwardGaps.push({
            trackId: defaults.trackId,
            handler: info.handler,
            deltaTicks: delta,
            deltaMs: continuity.deltaMs
          });
        } else if (delta / info.timescale < -0.2) {
          issues.push(
            "track-" + defaults.trackId + "-decode-timeline-overlap-" + continuity.deltaMs + "ms"
          );
        }
      }
      if (end !== null) previousTrackEnd2.set(defaults.trackId, end);
      tracks.push({
        trackId: defaults.trackId,
        handler: info.handler,
        timescale: info.timescale,
        decodeStart: base,
        decodeEnd: end,
        durationTicks: totalDuration,
        durationMs: info.timescale ? Math.round(totalDuration * 1e3 / info.timescale * 1e3) / 1e3 : null,
        samples: totalSamples,
        keyframes,
        nonSyncSamples: nonSync,
        sampleFlagsKnown: flagsKnown,
        sampleBytes: totalSize,
        minSampleDuration: minDuration,
        maxSampleDuration: maxDuration,
        compositionOffsetMin: minCto,
        compositionOffsetMax: maxCto,
        continuity
      });
    }
  }
  const mdatBytes = mdats.reduce((sum, box) => sum + box.size - (box.size >= 16 ? 8 : 8), 0);
  const sampleBytes = tracks.reduce((sum, item) => sum + item.sampleBytes, 0);
  if (sampleBytes && mdatBytes && sampleBytes > mdatBytes + 64) issues.push("trun-sample-size-exceeds-mdat-payload");
  return {
    topLevelBoxes: top.map((box) => box.type),
    moofCount: moofs.length,
    mdatCount: mdats.length,
    mdatPayloadBytes: mdatBytes,
    trunSampleBytes: sampleBytes,
    tracks,
    issues,
    forwardGaps,
    audioEpochBoundary: false
  };
}
function log(event, fields = {}) {
  console.error(JSON.stringify({ component: "lsr-hls-remux", event, ...fields }));
}
if (!import_mux.default?.mp4?.Transmuxer) {
  throw new Error("mux.js MPEG-TS Transmuxer export is unavailable");
}
var transmuxer = new import_mux.default.mp4.Transmuxer({
  baseMediaDecodeTime: 0,
  keepOriginalTimestamps: true,
  remux: true
});
var activeBatch = null;
var firstInitSegment = null;
var emittedInit = false;
var fatalReason = "";
var trackInfo = { hasAudio: false, hasVideo: false };
var inputSegmentCount = 0;
var outputSegmentCount = 0;
var fragmentCount = 0;
var videoSamplesTotal = 0;
var audioSamplesTotal = 0;
var videoKeyframesTotal = 0;
var timelineIssueCount = 0;
var trackMap = /* @__PURE__ */ new Map();
var previousTrackEnd = /* @__PURE__ */ new Map();
var activeBatchMetrics = null;
var activeBatchAudioMissing = false;
transmuxer.on("trackinfo", (info) => {
  trackInfo.hasAudio = trackInfo.hasAudio || Boolean(info?.hasAudio);
  trackInfo.hasVideo = trackInfo.hasVideo || Boolean(info?.hasVideo);
  log("trackinfo", { hasAudio: trackInfo.hasAudio, hasVideo: trackInfo.hasVideo });
});
transmuxer.on("log", (entry) => {
  log("demux", {
    level: String(entry?.level || "info"),
    stream: String(entry?.stream || ""),
    message: String(entry?.message || "").slice(0, 320)
  });
});
transmuxer.on("data", (segment) => {
  if (!activeBatch || fatalReason) return;
  const init = segment?.initSegment;
  const media = segment?.data;
  if (!(init instanceof Uint8Array) || init.length < 16 || !(media instanceof Uint8Array) || media.length === 0) {
    fatalReason = "transmuxer-emitted-invalid-init-or-media-segment";
    return;
  }
  if (firstInitSegment === null) {
    firstInitSegment = new Uint8Array(init);
    try {
      trackMap = parseTrackMap(firstInitSegment);
      log("init-track-map", { tracks: Array.from(trackMap.values()) });
    } catch (error) {
      log("init-track-map-error", { message: String(error?.message || error).slice(0, 200) });
    }
  } else if (!equalBytes(firstInitSegment, init)) {
    if (!(activeBatchAudioMissing && compatibleVideoOnlyInit(init))) {
      fatalReason = "codec-or-track-configuration-changed-mid-recording";
      return;
    }
  }
  let mediaDiagnostics = null;
  try {
    mediaDiagnostics = inspectFragment(media, trackMap, previousTrackEnd);
    fragmentCount++;
    for (const track of mediaDiagnostics.tracks) {
      if (track.handler === "vide") {
        videoSamplesTotal += track.samples;
        videoKeyframesTotal += track.keyframes;
        if (activeBatchMetrics) activeBatchMetrics.videoSamples += track.samples;
        if (activeBatchMetrics) activeBatchMetrics.videoKeyframes += track.keyframes;
      } else if (track.handler === "soun") {
        audioSamplesTotal += track.samples;
        if (activeBatchMetrics) activeBatchMetrics.audioSamples += track.samples;
      }
    }
    if (mediaDiagnostics.issues.length) {
      timelineIssueCount += mediaDiagnostics.issues.length;
      if (activeBatchMetrics) {
        activeBatchMetrics.issues.push(...mediaDiagnostics.issues);
        activeBatchMetrics.otherTimelineIssue = true;
      }
    }
    if (mediaDiagnostics.forwardGaps.length && activeBatchMetrics) {
      activeBatchMetrics.forwardGaps.push(...mediaDiagnostics.forwardGaps);
      log("source-timeline-forward-gaps-preserved", {
        inputSegment: inputSegmentCount,
        fragment: fragmentCount,
        forwardGaps: mediaDiagnostics.forwardGaps,
        sourceTimestampsMutated: false,
        syntheticSilenceInsertion: false
      });
    }
    if (mediaDiagnostics.issues.length || mediaDiagnostics.forwardGaps.length) {
      log("fragment-diagnostics", {
        inputSegment: inputSegmentCount,
        fragment: fragmentCount,
        diagnostics: mediaDiagnostics
      });
    }
  } catch (error) {
    log("fragment-diagnostics-error", {
      inputSegment: inputSegmentCount,
      fragment: fragmentCount + 1,
      message: String(error?.message || error).slice(0, 300),
      mediaBytes: media.length
    });
    if (activeBatchMetrics) activeBatchMetrics.issues.push("fragment-diagnostics-error");
  }
  if (!emittedInit) {
    activeBatch.push(concatBytes([firstInitSegment, media]));
    emittedInit = true;
  } else {
    activeBatch.push(new Uint8Array(media));
  }
});
async function main() {
  log("worker-start", {
    muxjsTransmuxer: true,
    persistentAcrossSegments: true,
    keepOriginalTimestamps: true,
    remux: true,
    syntheticSilenceInsertion: false
  });
  while (true) {
    const header = await readExact(4);
    if (header === null) break;
    const inputWord = new DataView(header.buffer, header.byteOffset, 4).getUint32(0, true);
    if (inputWord === 0) break;
    const audioMissing = Boolean(inputWord & 2147483648);
    const length = inputWord & 2147483647;
    if (!length || length > MAX_SEGMENT_BYTES) {
      throw new Error("input TS segment exceeds 64 MiB safety limit or has an invalid length");
    }
    const payload = await readExact(length);
    if (payload === null) throw new Error("unexpected EOF before TS segment payload");
    activeBatch = [];
    activeBatchMetrics = { videoSamples: 0, audioSamples: 0, videoKeyframes: 0, issues: [], forwardGaps: [], audioEpochBoundary: false, otherTimelineIssue: false };
    activeBatchAudioMissing = audioMissing;
    fatalReason = "";
    inputSegmentCount++;
    const started = performance.now();
    transmuxer.setRemux(!audioMissing);
    transmuxer.push(payload);
    transmuxer.flush();
    if (fatalReason) {
      log("segment-rejected", {
        index: inputSegmentCount,
        reason: fatalReason,
        inputBytes: payload.length
      });
      throw new Error(fatalReason);
    }
    if (inputSegmentCount === 1 && (!trackInfo.hasAudio || !trackInfo.hasVideo)) {
      throw new Error("first TS segment did not expose both H.264 video and AAC audio tracks");
    }
    const output = activeBatch.length ? concatBytes(activeBatch) : new Uint8Array(0);
    if (activeBatchMetrics?.issues?.length) {
      const issues = activeBatchMetrics.issues.slice(0, 16);
      log("segment-timeline-rejected", {
        index: inputSegmentCount,
        reason: "fmp4-track-decode-timeline-boundary",
        issues,
        outputBytesWithheld: output.length,
        outputVideoSamples: activeBatchMetrics.videoSamples,
        outputAudioSamples: activeBatchMetrics.audioSamples,
        sourceBatchWritten: false
      });
      await writeAll(Deno.stdout, u32le(OUTPUT_BATCH_REJECTED));
      throw new Error("segment-timeline-rejected-before-output");
    }
    if (audioMissing && (!output.length || (activeBatchMetrics?.videoSamples || 0) <= 0)) {
      throw new Error("aac-missing-segment-did-not-produce-video-only-fmp4");
    }
    if (output.length) {
      await writeAll(Deno.stdout, u32le(output.length));
      await writeAll(Deno.stdout, output);
      outputSegmentCount++;
    }
    await writeAll(Deno.stdout, u32le(OUTPUT_BATCH_END));
    log("segment-remuxed", {
      index: inputSegmentCount,
      inputBytes: payload.length,
      outputBytes: output.length,
      audioMissing,
      videoOnlyFragment: audioMissing,
      elapsedMs: Math.round(performance.now() - started),
      hasAudio: trackInfo.hasAudio,
      hasVideo: trackInfo.hasVideo,
      outputVideoSamples: activeBatchMetrics?.videoSamples || 0,
      outputAudioSamples: activeBatchMetrics?.audioSamples || 0,
      outputVideoKeyframes: activeBatchMetrics?.videoKeyframes || 0,
      timelineIssues: activeBatchMetrics?.issues || [],
      sourceForwardGapsPreserved: activeBatchMetrics?.forwardGaps || [],
      syntheticSilenceInsertion: false,
      sourceTimestampsMutated: false
    });
    activeBatch = null;
    activeBatchMetrics = null;
    activeBatchAudioMissing = false;
  }
  log("worker-finish", {
    inputSegments: inputSegmentCount,
    outputSegments: outputSegmentCount,
    initSegmentWritten: emittedInit,
    diagnosticFragments: fragmentCount,
    diagnosticVideoSamples: videoSamplesTotal,
    diagnosticAudioSamples: audioSamplesTotal,
    diagnosticVideoKeyframes: videoKeyframesTotal,
    diagnosticTimelineIssues: timelineIssueCount
  });
}
try {
  await main();
} catch (error) {
  log("worker-failed", {
    error: String(error?.name || "Error"),
    message: String(error?.message || error).slice(0, 400),
    inputSegments: inputSegmentCount,
    outputSegments: outputSegmentCount
  });
  Deno.exit(3);
}
