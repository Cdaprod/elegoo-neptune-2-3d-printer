import test from 'node:test';
import assert from 'node:assert/strict';
import {isReportedPaused, verifiedPausedIdentity, formatPauseDuration} from '../src/mks_wifi_bridge/static/pause_notice.js';

const snapshot=()=>({connection:{connected:true},stale:false,data_age_seconds:1,
  telemetry:{connection_transport:'usb',printer_state:{status:'available',value:'paused'},
    content_identity:{status:'available',value:{origin:'local',algorithm:'sha1',path:'part.gcode',digest:'a'.repeat(40)}}}});
test('fresh host, external and stale pause observations remain distinct',()=>{
  const s=snapshot();
  assert.equal(isReportedPaused(s),true);
  s.telemetry.printer_state.value='idle';s.print_job={status:'paused'};
  assert.equal(isReportedPaused(s),true);
  assert.equal(verifiedPausedIdentity(s),null);
  s.stale=true;
  assert.equal(isReportedPaused(s),false);
});
test('controls require fresh exact USB local identity',()=>{
  const s=snapshot();
  assert.deepEqual(verifiedPausedIdentity(s),{path:'part.gcode',digest:'a'.repeat(40)});
  s.telemetry.connection_transport='wifi';
  assert.equal(verifiedPausedIdentity(s),null);
  s.telemetry.connection_transport='usb';s.data_age_seconds=6;
  assert.equal(verifiedPausedIdentity(s),null);
});
test('elapsed time is never invented',()=>{
  assert.equal(formatPauseDuration(null),'Not reported');
  assert.equal(formatPauseDuration(3661),'1h 01m 01s');
});
