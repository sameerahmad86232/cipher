package com.koshur.koshur_noor;

import android.app.Activity;
import android.os.Bundle;
import android.content.Intent;
import android.media.*;
import android.widget.*;
import android.view.*;
import android.graphics.Color;
import java.io.*;
import java.nio.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.zip.*;
import ai.onnxruntime.*;
import org.json.JSONArray;

public class SpeechActivity extends Activity {
    final ExecutorService worker=Executors.newSingleThreadExecutor();
    File dir;
    TextView status;
    Button install,record;
    EditText transcript;
    volatile boolean listening;
    Engine engine;
    Button button(LinearLayout box,String label,View.OnClickListener action){
        Button b=new Button(this);
        b.setText(label); b.setAllCaps(false); b.setOnClickListener(action);
        box.addView(b); return b;
    }
    public void onCreate(Bundle state){
        super.onCreate(state);
        dir=new File(getFilesDir(),"cipher16");
        ScrollView scroll=new ScrollView(this);
        LinearLayout box=new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        int p=(int)(24*getResources().getDisplayMetrics().density);
        box.setPadding(p,p*2,p,p);
        scroll.addView(box);setContentView(scroll);
        scroll.setBackgroundColor(Color.rgb(244,247,241));
        TextView title=new TextView(this);title.setText("Kashmiri speech to text");title.setTextSize(26);title.setTextColor(0xff104735);box.addView(title);
        status=new TextView(this);status.setTextSize(17);status.setPadding(0,p,0,p);status.setTextColor(0xff234d40);box.addView(status);
        install=button(box,"Import FP16 ZIP",v->startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*"),10));
        record=button(box,"Record",v->{
            if(listening){listening=false;record.setEnabled(false);return;}
            if(checkSelfPermission(android.Manifest.permission.RECORD_AUDIO)!=0){
                requestPermissions(new String[]{android.Manifest.permission.RECORD_AUDIO},11);return;
            }
            listening=true; install.setEnabled(false);record.setText("Stop");
            status.setText("Listening · up to 30 seconds");
            worker.execute(this::capture);
        });
        transcript=new EditText(this);transcript.setMinLines(5);transcript.setTextDirection(View.TEXT_DIRECTION_RTL);
        transcript.setTextColor(0xff103d30);transcript.setTextSize(23);box.addView(transcript);
        button(box,"Copy transcript",v->getSystemService(android.content.ClipboardManager.class).setPrimaryClip(android.content.ClipData.newPlainText("Kashmiri",transcript.getText())));
        button(box,"Back",v->finish());
        ready(dir.exists()?"Ready · recordings stay on this device":"Select Cipher-Kashmiri-FP16.zip once. Keep 1.5 GB free for installation.");
    }
    void ready(String s){
        status.setText(s);install.setEnabled(!dir.exists());record.setText("Record");record.setEnabled(dir.exists());
    }
    protected void onActivityResult(int code,int result,Intent data){
        super.onActivityResult(code,result,data);
        if(code!=10||result!=RESULT_OK||data==null)return;
        status.setText("Installing offline model…");install.setEnabled(false);
        worker.execute(()->{
            File tmp=new File(getFilesDir(),"cipher16-install");
            Set<String> names=new HashSet<>(Arrays.asList("encoder.ks.fp16.onnx","encoder.ks.fp16.onnx.data","c3.bin","c4.bin","ks.json","SOURCE.txt","rnnt_decoder.onnx","joint_enc.onnx","joint_pred.onnx","joint_pre_net.onnx","joint_post_net_ks.onnx"));
            try{
                tmp.mkdirs();
                try(ZipInputStream z=new ZipInputStream(new BufferedInputStream(getContentResolver().openInputStream(data.getData())))){
                    ZipEntry entry;byte[] buf=new byte[131072];long total=0;
                    while((entry=z.getNextEntry())!=null){
                        String name=entry.getName();
                        if(!names.remove(name)||entry.getMethod()!=0)throw new IOException("Invalid model package");
                        try(FileOutputStream out=new FileOutputStream(new File(tmp,name))){
                            int n;while((n=z.read(buf))!=-1){
                                total+=n;if(total>1303203573L)throw new IOException("Oversized archive");
                                out.write(buf,0,n);
                            }
                        }
                    }
                }
                if(!names.isEmpty()||new File(tmp,"encoder.ks.fp16.onnx.data").length()<1100000000L||!tmp.renameTo(dir))throw new IOException("Incomplete model");
                runOnUiThread(()->ready("Installed · ready offline"));
            }catch(Exception err){runOnUiThread(()->ready("Import failed · "+err.getMessage()));}
        });
    }
    protected void onPause(){listening=false;super.onPause();}
    protected void onDestroy(){worker.execute(()->{if(engine!=null)engine.close();});worker.shutdown();super.onDestroy();}
    void capture(){
        try{
            short[] pcm=new short[480000];int count=0;
            AudioRecord mic=new AudioRecord(MediaRecorder.AudioSource.MIC,16000,16,2,Math.max(8192,AudioRecord.getMinBufferSize(16000,16,2)));
            try{
                mic.startRecording();
                while(listening&&count<pcm.length){
                    int n=mic.read(pcm,count,Math.min(1600,pcm.length-count));
                    if(n<=0)throw new IOException("Microphone unavailable");
                    count+=n;
                }
            }finally{mic.release();listening=false;}
            if(count<4000)throw new IOException("Record a longer clip");
            runOnUiThread(()->{record.setEnabled(false);status.setText("Transcribing offline…");});
            if(engine==null)engine=new Engine(dir);
            String text=engine.decode(pcm,count);
            runOnUiThread(()->{transcript.setText(text);ready(text.isEmpty()?"No speech detected":"Review your transcript");});
        }catch(Exception err){listening=false;runOnUiThread(()->ready("Recording or transcription failed · "+err.getMessage()));}
    }

    static class Engine {
        OrtEnvironment env=OrtEnvironment.getEnvironment();
        Map<String,OrtSession> sessions=new HashMap<>();
        float[] window,mel;
        JSONArray vocab;
        static byte[] bytes(File file)throws Exception{
            byte[] b=new byte[Math.toIntExact(file.length())];
            try(DataInputStream in=new DataInputStream(new FileInputStream(file))){in.readFully(b);}return b;
        }
        static float[] floats(File f,int n)throws Exception{
            float[] a=new float[n];ByteBuffer.wrap(bytes(f)).order(ByteOrder.LITTLE_ENDIAN).asFloatBuffer().get(a);return a;
        }
        Engine(File dir)throws Exception{
            window=floats(new File(dir,"c3.bin"),400);
            mel=floats(new File(dir,"c4.bin"),257*80);
            vocab=new JSONArray(new String(bytes(new File(dir,"ks.json")),"UTF-8"));
            try(OrtSession.SessionOptions opts=new OrtSession.SessionOptions()){
                opts.setIntraOpNumThreads(2);
                opts.setOptimizationLevel(OrtSession.SessionOptions.OptLevel.NO_OPT);
                for(String name:new String[]{"encoder.ks.fp16","rnnt_decoder","joint_enc","joint_pred","joint_pre_net","joint_post_net_ks"})
                    sessions.put(name,env.createSession(new File(dir,name+".onnx").getPath(),opts));
            }catch(Exception ex){close();throw ex;}
        }
        void close(){for(OrtSession s:sessions.values())try{s.close();}catch(Exception ignored){}}
        float[][][] features(short[] pcm,int n){
            int frames=n/160+1;
            float[][] y=new float[80][frames];
            for(int t=0;t<frames;t++){
                double[] r=new double[512],im=new double[512];
                for(int j=0;j<400;j++){
                    int k=Math.abs(t*160+j-200);if(k>=n)k=2*n-2-k;
                    r[Integer.reverse(j+56)>>>23]=(pcm[k]-(k==0?0:.97f*pcm[k-1]))/32768f*window[j];
                }
                for(int h=1;h<512;h*=2)for(int k=0;k<h;k++){
                    double a=Math.cos(Math.PI*k/h),b=-Math.sin(Math.PI*k/h);
                    for(int i=k;i<512;i+=2*h){
                        int j=i+h;double u=a*r[j]-b*im[j],v=a*im[j]+b*r[j];
                        r[j]=r[i]-u;im[j]=im[i]-v;r[i]+=u;im[i]+=v;
                    }
                }
                for(int k=0;k<=256;k++){
                    double p=r[k]*r[k]+im[k]*im[k];
                    for(int m=0;m<80;m++)y[m][t]+=p*mel[k*80+m];
                }
            }
            for(float[] row:y){
                double mean=0,var=0;
                for(int i=0;i<frames;i++){row[i]=(float)Math.log(row[i]+5.96046448e-8);mean+=row[i];}
                mean/=frames;
                for(float x:row)var+=(x-mean)*(x-mean);
                double sd=Math.sqrt(Math.max(5.96046448e-8,var/(frames-1)))+.00001;
                for(int i=0;i<frames;i++)row[i]=(float)((row[i]-mean)/sd);
            }
            return new float[][][]{y};
        }
        Object[] infer(String name,String[] outputs,Object... kv)throws Exception{
            Map<String,OnnxTensor> in=new HashMap<>();
            try{
                for(int i=0;i<kv.length;i+=2)in.put((String)kv[i],OnnxTensor.createTensor(env,kv[i+1]));
                try(OrtSession.Result res=sessions.get(name).run(in)){
                    Object[] values=new Object[outputs.length];
                    for(int i=0;i<outputs.length;i++)values[i]=res.get(outputs[i]).get().getValue();
                    return values;
                }
            }finally{for(OnnxTensor tensor:in.values())tensor.close();}
        }
        float[][][] joint(String name,float[][][] x)throws Exception{
            return (float[][][])infer(name,new String[]{"output"},"input",x)[0];
        }
        float[][][] transpose(float[][][] x){
            float[][][] y=new float[1][x[0][0].length][x[0].length];
            for(int i=0;i<x[0].length;i++)for(int j=0;j<y[0].length;j++)y[0][j][i]=x[0][i][j];
            return y;
        }
        String decode(short[] pcm,int n)throws Exception{
            float[][][] x=features(pcm,n);
            float[][][] enc=(float[][][])infer("encoder.ks.fp16",new String[]{"outputs"},"audio_signal",x,"length",new long[]{x[0][0].length})[0];
            float[][] frames=joint("joint_enc",transpose(enc))[0];
            int last=256;
            Object h=new float[2][1][640],c=new float[2][1][640];
            StringBuilder text=new StringBuilder();
            Object[] state=null;float[] pred=null;
            for(float[] f:frames)for(int k=0;k<10;k++){
                if(pred==null){
                    state=infer("rnnt_decoder",new String[]{"outputs","states","162"},"targets",new int[][]{{last}},"target_length",new int[]{1},"states.1",h,"onnx::Slice_3",c);
                    pred=joint("joint_pred",transpose((float[][][])state[0]))[0][0];
                }
                float[] sum=f.clone();for(int i=0;i<f.length;i++)sum[i]+=pred[i];
                float[] logits=joint("joint_post_net_ks",joint("joint_pre_net",new float[][][]{{sum}}))[0][0];
                int id=0;for(int j=1;j<logits.length;j++)if(logits[j]>logits[id])id=j;
                if(id==256)break;
                text.append(vocab.getString(id));last=id;h=state[1];c=state[2];pred=null;
            }
            return text.toString().replace('▁',' ').trim();
        }
    }
}
