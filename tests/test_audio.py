import math
import os
import struct
import time
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch
from bridge.operations import ResolveOperations, OperationError, TEMP_OUTPUT_MAX_AGE
from fakes import Clip, Media, Project, Resolve

class AudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.directory=Path(self.tmp.name)
        self.source=self.directory/'input.wav';self.clip=Clip(0,48,Media(self.source),kind='audio')
        self.project=Project([self.clip]);self.op=ResolveOperations(lambda:Resolve(self.project))
        self.write([(0,0)]*96000)
    def write(self,frames,channels=2):
        with wave.open(str(self.source),'wb') as w:
            w.setnchannels(channels);w.setsampwidth(2);w.setframerate(48000)
            w.writeframes(b''.join(struct.pack('<'+'h'*channels,*f) for f in frames))
    def run_audio(self,action,playhead=0,**kw):
        def decode(command,**kwargs):
            # Emulate ffmpeg's range decoding, preserving channel layout.
            start=float(command[command.index('-ss')+1]);duration=float(command[command.index('-t')+1])
            with wave.open(str(self.source),'rb') as src:
                src.setpos(min(src.getnframes(),round(start*src.getframerate())))
                raw=src.readframes(round(duration*src.getframerate()))
                with wave.open(command[-1],'wb') as dst:dst.setparams(src.getparams());dst.writeframes(raw)
            return Mock(returncode=0,stderr=b'')
        with patch('shutil.which',return_value='ffmpeg'),patch('subprocess.run',side_effect=decode),patch('tempfile.gettempdir',return_value=self.tmp.name),patch.object(self.op,'_playhead_frame',return_value=playhead):
            return self.op._op_timeline_audio(dict(action=action,item_id=self.clip.uid,**kw))

    def test_channel_stats_and_partial_windows_across_multiple_blocks(self):
        # The last sample is the loudest and occurs after two 32k-frame blocks.
        self.write([(1000, -300)] * 68000 + [(-32768, 32767)])
        result = self.run_audio("analyze")
        self.assertTrue(result["is_clipping"])
        self.assertEqual([row["peak_dbfs"] for row in result["channel_levels"]], [0.0, 0.0])
        expected = math.sqrt((68000 * (1000 ** 2 + 300 ** 2) + 32768 ** 2 + 32767 ** 2) / (68001 * 2))
        self.assertEqual(result["rms_dbfs"], round(20 * math.log10(expected / 32768), 2))
        envelope = self.run_audio("energy_envelope")["envelope"]
        self.assertEqual(len(envelope), 29)
        self.assertEqual(envelope[-1]["time_sec"], 1.4)
        self.assertGreater(envelope[-1]["rms_dbfs"], envelope[-2]["rms_dbfs"])

    def test_streamed_windows_and_cleanup_on_analysis_error(self):
        self.write([(0, 0)] * 48000 + [(25000, 20000)] * 48000)
        self.assertEqual(self.run_audio("onsets", lead_offset_ms=0)["onsets"],
                         [{"onset_sec": 1.0, "frame": 24, "timeline_frame": 24}])
        clusters = self.run_audio("vad_clusters")["clusters"]
        self.assertEqual([(row["start_sec"], row["end_sec"]) for row in clusters], [(1.0, 2.0)])
        with self.assertRaisesRegex(OperationError, "threshold_db"):
            self.run_audio("vad_clusters", threshold_db=float("nan"))
        self.assertFalse(list((self.directory / "resolve-audio-analysis").glob("*.wav")))

    def test_afconvert_uses_bounded_reads_and_export_does_not_materialize_pcm(self):
        def decode(command, **kwargs):
            Path(command[-1]).write_bytes(self.source.read_bytes())
            return Mock(returncode=0)

        sizes = []
        read = wave.Wave_read.readframes

        def record(source, count):
            sizes.append(count)
            return read(source, count)

        with patch.object(self.op, "_ffmpeg_path", return_value=None), \
                patch("shutil.which", return_value="afconvert"), \
                patch("subprocess.run", side_effect=decode), \
                patch("tempfile.gettempdir", return_value=self.tmp.name), \
                patch.object(wave.Wave_read, "readframes", record):
            result = self.op.dispatch("timeline_audio", dict(action="export_slice", item_id=self.clip.uid))
        self.assertEqual(result["duration_sec"], 2)
        self.assertEqual(sizes, [32768, 32768, 30464, 1])

    def test_stereo_cancellation_does_not_hide_peak(self):
        self.write([(32767,-32767)]*96000);r=self.run_audio('analyze')
        self.assertGreater(r['peak_dbfs'],-0.01);self.assertTrue(r['is_clipping']);self.assertEqual(len(r['channel_levels']),2)
    def test_loud_single_channel_detected(self):
        self.write([(32767,0)]*96000);r=self.run_audio('analyze');self.assertTrue(r['is_clipping'])
    def test_entire_silent_clip_detected(self):
        r=self.run_audio('silence_cuts');self.assertEqual(len(r['cuts']),1);self.assertEqual(r['cuts'][0]['end_frame'],48)
    def test_trailing_silence_closed(self):
        self.write([(10000,10000)]*48000+[(0,0)]*48000)
        r=self.run_audio('silence_cuts');self.assertEqual(r['cuts'][0]['start_sec'],1);self.assertEqual(r['cuts'][0]['end_sec'],2)
    def test_export_is_trimmed(self):
        r=self.run_audio('export_slice',playhead=24)
        with wave.open(r['wav_path'],'rb') as w:self.assertEqual(w.getnframes()/w.getframerate(),1)
        self.assertEqual(r['duration_sec'],1);self.assertEqual(r['timeline_start_frame'],24)
    def test_absolute_silence_coordinates(self):
        self.clip.start=86400;self.clip.end=86448
        r=self.run_audio('silence_cuts',playhead=86424)
        self.assertEqual(r['cuts'][0]['timeline_start_frame'],86424);self.assertEqual(r['cuts'][0]['timeline_end_frame'],86448)
    def test_duration_cap_is_explicit(self):
        r=self.run_audio('analyze',max_duration_seconds=0.5);self.assertEqual(r['duration_sec'],0.5);self.assertTrue(r['truncated'])
    def test_whole_clip_ignores_playhead_offset(self):
        r=self.run_audio('analyze',playhead=24,whole_clip=True);self.assertEqual(r['duration_sec'],2)
    def test_non_wav_results_cleaned(self):
        self.run_audio('silence_cuts');self.assertFalse(list((self.directory/'resolve-audio-analysis').glob('*.wav')))
    def test_invalid_threshold(self):
        with self.assertRaises(OperationError):self.run_audio('silence_cuts',silence_threshold_db=float('nan'))
    def test_analyze_does_not_keep_wav(self):
        r=self.run_audio('analyze');self.assertNotIn('wav_path',r)
        self.assertFalse(list((self.directory/'resolve-audio-analysis').glob('*.wav')))
    def test_old_temp_outputs_pruned(self):
        folder=self.directory/'resolve-audio-analysis';folder.mkdir()
        old,recent,other=folder/'slice_old.wav',folder/'slice_recent.wav',folder/'notes.txt'
        for path in (old,recent,other):path.write_bytes(b'x')
        stale=time.time()-TEMP_OUTPUT_MAX_AGE-60
        os.utime(old,(stale,stale));os.utime(other,(stale,stale))
        r=self.run_audio('export_slice');self.assertTrue(Path(r['wav_path']).is_file())
        self.assertFalse(old.exists());self.assertTrue(recent.exists());self.assertTrue(other.exists())

class TrimmedClipSyncTests(unittest.TestCase):
    """Regression: captions drifted when the clip under the playhead was trimmed or not first."""
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.directory=Path(self.tmp.name)
        self.source=self.directory/'dialogue.wav'
        # Seconds 0-2 silent, 2-4 loud: only the correct source window sees the loud half.
        with wave.open(str(self.source),'wb') as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(48000)
            w.writeframes(struct.pack('<h',0)*96000+struct.pack('<h',20000)*96000)
        media=Media(self.source)
        self.first=Clip(86400,86448,media,source=0,kind='audio',name='first')
        self.second=Clip(86448,86496,media,source=48,kind='audio',name='second')
        self.project=Project([self.first,self.second]);timeline=self.project.current
        timeline.start=86400;timeline.start_tc='01:00:00:00'
        self.op=ResolveOperations(lambda:Resolve(self.project))
    def run_audio(self,current,**kw):
        self.project.current.current=current;commands=[]
        def decode(command,**kwargs):
            commands.append(command);start=float(command[command.index('-ss')+1]);duration=float(command[command.index('-t')+1])
            with wave.open(str(self.source),'rb') as src:
                src.setpos(min(src.getnframes(),round(start*src.getframerate())));raw=src.readframes(round(duration*src.getframerate()))
                with wave.open(command[-1],'wb') as dst:dst.setparams(src.getparams());dst.writeframes(raw)
            return Mock(returncode=0,stderr=b'')
        with patch('shutil.which',return_value='ffmpeg'),patch('subprocess.run',side_effect=decode),patch('tempfile.gettempdir',return_value=self.tmp.name):
            return self.op._op_timeline_audio(dict(track_index=1,**kw)),commands
    def test_trimmed_second_clip_under_playhead(self):
        r,commands=self.run_audio('01:00:03:00',action='analyze')
        self.assertEqual(r['clip_name'],'second');self.assertEqual(r['timeline_start_frame'],86472)
        # Clip starts 2 s into its source (left trim) and the playhead is 1 s into the clip.
        self.assertEqual(r['source_start_sec'],3.0);self.assertEqual(float(commands[0][commands[0].index('-ss')+1]),3.0)
        self.assertEqual(r['duration_sec'],1.0);self.assertGreater(r['rms_dbfs'],-10)
    def test_untrimmed_first_clip_is_silent(self):
        r,_=self.run_audio('01:00:00:12',action='silence_cuts')
        self.assertEqual(r['clip_name'],'first');self.assertEqual(r['source_start_sec'],0.5)
        self.assertEqual(r['cuts'][0]['timeline_start_frame'],86412);self.assertEqual(r['cuts'][0]['timeline_end_frame'],86448)
    def test_whole_clip_uses_trim_in_point(self):
        r,_=self.run_audio('01:00:03:00',action='silence_cuts',whole_clip=True)
        self.assertEqual(r['source_start_sec'],2.0);self.assertEqual(r['cuts'],[])
