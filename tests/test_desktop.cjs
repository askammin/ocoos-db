const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {_electron} = require(process.env.OCOOS_PLAYWRIGHT ?? 'playwright');

async function main() {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'ocoos-desktop-'));
  const app = await _electron.launch({executablePath:process.argv[2],
    args:process.env.OCOOS_DEV_APP ? [process.env.OCOOS_DEV_APP] : [],
    env:{...process.env,OCOOS_DB_USER_DATA:directory}});
  try {
    const page = await app.firstWindow();
    await page.getByRole('heading',{name:'Query workspace'}).waitFor({timeout:20000});
    await page.getByRole('cell',{name:'Avery Cole',exact:true}).waitFor({timeout:20000});
    assert.equal(await page.getByRole('heading',{name:'Query workspace'}).count(),1);
    await page.getByRole('button',{name:'Profile',exact:true}).click();
    await page.getByText('14 rows scanned',{exact:false}).waitFor();
    await page.getByRole('button',{name:'Results',exact:true}).click();
    await page.getByRole('textbox',{name:'SQL query'}).fill('SELECT club_name FROM clubs ORDER BY club_name');
    await page.getByRole('button',{name:/Run query/}).click();
    await page.getByRole('cell',{name:'Harbor Athletic',exact:true}).waitFor();
    const products = await page.evaluate(async ({directory,output}) => {
      const source = {path:directory};
      const run = (action,args) => window.ocoos.run({id:crypto.randomUUID(),action,args});
      const capabilities = await run('capabilities',{});
      const xlsx = await run('export',{source,table:'roster',format:'xlsx',output});
      const verify = await run('query',{source:{path:output},table:'data',limit:100});
      return {xlsx,verify,capabilities};
    },{directory:path.join(directory,'Ocoos Demo.sqlite'),output:path.join(directory,'roster.xlsx')});
    assert.equal(products.xlsx.rows,14);
    assert.equal(products.verify.rows.length,14);
    assert.equal(products.verify.rows[0][1],'Avery Cole');
    assert.ok('h2' in products.capabilities.drivers);
    assert.ok(products.capabilities.local_analysis.includes('sqlite'));
    const reportPath = path.join(directory,'Local analysis.json');
    await app.evaluate(({dialog}, filePath) => {
      dialog.showSaveDialog = async () => ({canceled:false,filePath});
    },reportPath);
    await page.getByRole('button',{name:'Analyze local path',exact:true}).click();
    await page.getByRole('textbox',{name:'File path'}).fill('"' + path.join(directory,'Ocoos Demo.sqlite') + '"');
    await page.getByRole('textbox',{name:'Table name'}).fill('roster');
    await page.getByRole('button',{name:'Save analysis report',exact:true}).click();
    await page.getByText('14 rows analyzed. Report saved to Local analysis.json.',{exact:true}).waitFor();
    const report = JSON.parse(fs.readFileSync(reportPath,'utf8'));
    assert.equal(report.profile.rows_analyzed,14);
    assert.ok(report.profile.complete);
    assert.ok(!JSON.stringify(report).includes('Avery Cole'));
    const secondSource = path.join(directory,'Second local file.sqlite');
    const batchPath = path.join(directory,'Local batch.json');
    fs.copyFileSync(path.join(directory,'Ocoos Demo.sqlite'),secondSource);
    await app.evaluate(({dialog}, filePath) => {
      dialog.showSaveDialog = async () => ({canceled:false,filePath});
    },batchPath);
    await page.getByRole('button',{name:'Analyze local path',exact:true}).click();
    await page.getByRole('textbox',{name:'File paths'}).fill([path.join(directory,'Ocoos Demo.sqlite'),secondSource].join('\n'));
    await page.getByRole('textbox',{name:'Table name'}).fill('roster');
    await page.getByRole('button',{name:'Save analysis report',exact:true}).click();
    await page.getByText('28 rows analyzed. Report saved to Local batch.json.',{exact:true}).waitFor();
    assert.equal(JSON.parse(fs.readFileSync(batchPath,'utf8')).source_count,2);
    await page.getByRole('button',{name:'Administration',exact:true}).click();
    await page.getByRole('heading',{name:'Database overview'}).waitFor();
    const native = await page.evaluate(async paths => {
      const run = (action,args) => window.ocoos.run({id:crypto.randomUUID(),action,args});
      const source = {path:paths.sample};
      const integrity = await run('maintenance',{source,operation:'integrity'});
      await run('backup',{source,output:paths.backup});
      await run('restore',{backup:paths.backup,output:paths.restored,apply:true});
      const data = await run('query',{source:{path:paths.restored},sql:'SELECT count(*) FROM roster'});
      const ocr = paths.scan ? await run('open-document',{source:{path:paths.scan,report_mode:'ocr-table',ocr_columns:'45',ocr_header:true}}) : null;
      return {integrity,data,ocr};
    },{sample:path.join(directory,'Ocoos Demo.sqlite'),backup:path.join(directory,'backup.sqlite'),
       restored:path.join(directory,'restored.sqlite'),scan:process.env.OCOOS_SCAN_FIXTURE});
    assert.deepEqual(native.integrity.rows,[['ok']]);
    assert.deepEqual(native.data.rows,[[14]]);
    if (native.ocr) assert.deepEqual(native.ocr.result.rows.map(row => row[1]),['17','29','38']);

    await page.getByRole('button',{name:'Prepare',exact:true}).click();
    await page.getByRole('button',{name:'Add input',exact:true}).click();
    await page.locator('#dialog-form [name="table"]').selectOption({label:'main.roster'});
    await page.getByRole('dialog').getByRole('button',{name:'Add input'}).click();
    await page.getByRole('button',{name:'Add step',exact:true}).click();
    await page.locator('#dialog-form [name="action"]').selectOption('filter');
    await page.locator('#dialog-form [name="column"]').fill('goals');
    await page.locator('#dialog-form [name="operator"]').selectOption('>');
    await page.locator('#dialog-form [name="value"]').fill('9');
    await page.getByRole('dialog').getByRole('button',{name:'Add step'}).click();
    await page.getByRole('button',{name:'Preview',exact:true}).click();
    await page.getByRole('cell',{name:'Leonie Fischer',exact:true}).waitFor();
    assert.equal(await page.getByRole('cell',{name:'Avery Cole',exact:true}).count(),0);
    if (process.env.OCOOS_SCREENSHOT) {
      await page.getByRole('button',{name:'Explore',exact:true}).click();
      await page.locator('#tree button').filter({hasText:/^▦roster$/}).click();
      await page.getByRole('cell',{name:'Avery Cole',exact:true}).waitFor();
      await page.screenshot({path:process.env.OCOOS_SCREENSHOT});
    }
    console.log('Desktop smoke passed: SQL, profiling, Excel round trip and visual workflow.');
  } finally {
    await app.close();
    fs.rmSync(directory,{recursive:true,force:true});
  }
}
main().catch(error => {console.error(error); process.exitCode=1;});
