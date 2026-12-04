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
