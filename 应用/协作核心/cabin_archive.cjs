// Compressed, inactive Codex sessions: retain only the final task boundary.
const {createZstdDecompress}=require('node:zlib')
const {pipeline}=require('node:stream/promises')
let last=null
async function scan(stream){
 let prefix='',size=0
 for await(const data of stream){
  size+=data.length
  if(size>256*1024*1024)throw Error('archive exceeds local limit')
  let start=0
  while(start<data.length){
   const nl=data.indexOf(10,start),end=nl<0?data.length:nl
   if(prefix.length<512)prefix+=data.toString('latin1',start,Math.min(end,start+512-prefix.length))
   if(nl<0)break
   const m=prefix.match(/^\{\s*"timestamp"\s*:\s*"([0-9T:.+Z-]+)"\s*,\s*(?:"ordinal"\s*:\s*\d+\s*,\s*)?"type"\s*:\s*"event_msg"\s*,\s*"payload"\s*:\s*\{\s*"type"\s*:\s*"(task_started|task_complete|turn_completed|turn_aborted|task_aborted)"/)
   if(m)last={time:m[1],type:m[2]}
   prefix=''
   start=nl+1
  }
 }
}
pipeline(process.stdin,createZstdDecompress(),scan).then(()=>process.stdout.write(JSON.stringify(last))).catch(()=>{process.exitCode=1})
