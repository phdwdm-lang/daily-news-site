// In-memory Site service access through hidden stdin; no stored credentials.
export function parseCredential(raw){
  let value;try{value=JSON.parse(raw);}catch{throw new Error('Credential input must be one JSON object');}
  if(typeof value?.siwc_bypass_bearer_token!=='string' || !value.siwc_bypass_bearer_token.trim() || /[\r\n]/.test(value.siwc_bypass_bearer_token))throw new Error('Credential input is missing a valid Site service token');
  return value.siwc_bypass_bearer_token;
}

export async function readCredentialStdin(){
  return await new Promise((resolve,reject)=>{
    let value='',done=false;
    const terminal=process.stdin.isTTY;
    const finish=(error)=>{
      if(done)return;done=true;
      process.stdin.removeListener('data',onData);
      process.stdin.removeListener('end',onEnd);
      if(terminal)process.stdin.setRawMode(false);
      process.stdin.pause();
      error?reject(error):resolve(value);
    };
    const onData=chunk=>{
      value+=chunk;
      if(value.includes('\u0003'))finish(new Error('Upload cancelled'));
      else if(value.length>16384)finish(new Error('Credential input is too large'));
      else if(value.includes('\n')||value.includes('\r'))finish();
    };
    const onEnd=()=>finish();
    if(terminal){
      process.stdin.setRawMode(true);
      process.stderr.write('Ready for Site credential JSON on stdin (input is hidden).\n');
    }
    process.stdin.setEncoding('utf8');
    process.stdin.on('data',onData);
    process.stdin.once('end',onEnd);
    process.stdin.resume();
  });
}
