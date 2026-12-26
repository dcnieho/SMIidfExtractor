function tests = test_readIDF
% Compare output of readIDF to that of SMI's own reader, for all IDF files in data/
% Run with: runtests('tests/test_readIDF.m')
% See smi_reference.cs for how to make the reference (.json) for further IDF files
tests = functiontests(localfunctions);
end

function setupOnce(testCase)
here = fileparts(mfilename('fullpath'));
testCase.applyFixture(matlab.unittest.fixtures.PathFixture(fileparts(here)));
testCase.TestData.dir = fullfile(here,'data');
testCase.TestData.tmp = [tempname '.idf'];
end

function teardownOnce(testCase)
if exist(testCase.TestData.tmp,'file')
    delete(testCase.TestData.tmp);
end
end

function testAgainstSMI(testCase)
files = dir(fullfile(testCase.TestData.dir,'*.idf'));
verifyNotEmpty(testCase,files);
for f=1:length(files)
    file = fullfile(testCase.TestData.dir,files(f).name);
    ref  = jsondecode(fileread([file(1:end-3) 'json'],'Encoding','UTF-8'));
    rec  = verifyWarningFree(testCase,@() readIDF(file));
    compare(testCase,rec,ref,files(f).name);
end
end

function compare(testCase,rec,ref,file)
check = @(val,ref,name) verifyEqual(testCase,val,ref,sprintf('%s: %s',file,name));
h = ref.header;
for k={'idfVersion','subject','description','sampleInterval','stimulusPath','diameterFactor'}
    check(rec.(k{1}),h.(k{1}),k{1});
end
check(datenum(rec.datetime),datenum(h.datetime,'yyyy-mm-dd HH:MM:SS'),'datetime'); %#ok<DATNM>
check(rec.scrPix,h.scrPix.','scrPix');
check(rec.mirrored,h.mirrored.'~=0,'mirrored');
check(rec.geom.headDist,h.headDist,'headDist');
check(rec.geom.scrSz,h.scrSz.','scrSz');
units = {'px';'mm';'px^2';'mm^2';'deg'};
check(struct2cell(rec.units),units(h.units+1),'units');
cal = rec.calibration;
check(cal.method,h.calMethod,'calibration method');
check(cal.quality,h.calQuality,'calibration quality');
if h.idfVersion<9
    check(cal.points,h.calPoints,'calibration points');
else
    for k={'computerName','osVersion','iViewVersion'}
        check(rec.(k{1}),h.(k{1}),k{1});
    end
    acq = struct2cell(rec.acquisition);
    check(cellfun(@double,acq(1:6)),h.filters,'filters');
    separators = {'unknown','trial','message'};
    check(acq{7},separators{h.separatorType+1},'separatorType');
    check(cellfun(@double,acq(8:9)),[h.trialCount; h.needsPlaneFile],'trialCount and needsPlaneFile');
    details = [cal.position cal.rawL cal.rawR cal.deviationL cal.deviationR].';
    check(details(:),h.calDetails(:),'calibration details');
    check(cal.coeffL(:),h.calCoeffL(:),'calibration coefficients L');
    check(cal.coeffR(:),reshape(h.calCoeffR,[],1),'calibration coefficients R');
end

samp = rec.samples;
for e={'L','R'}
    if isfield(samp,e{1})
        for k=fieldnames(samp.(e{1})).'
            samp.([e{1} '_' k{1}]) = samp.(e{1}).(k{1});
        end
        samp = rmfield(samp,e{1});
    end
end
check(sort(fieldnames(samp)),sort(fieldnames(ref.samples)),'sample fields');
verifyClass(testCase,samp.timestamp,'uint64');
for k=fieldnames(ref.samples).'
    refVal = ref.samples.(k{1});
    val    = samp.(k{1});
    if strcmp(k{1},'aux')
        if h.idfVersion>=9
            refVal = [refVal{:}].';
        end
        check(val,refVal,'aux');
    else
        check(double(val),refVal,k{1});
    end
end

verifyClass(testCase,rec.msgs.timeStamp,'uint64');
check(double(rec.msgs.timeStamp),reshape(ref.msgs.timeStamp,[],1),'message timestamps');
check(rec.msgs.setNum,reshape(ref.msgs.setNum,[],1),'message set numbers');
if isempty(ref.msgs.msg)
    verifyEmpty(testCase,rec.msgs.msg);
else
    check(rec.msgs.msg,ref.msgs.msg,'messages');
end
end

function testTruncated(testCase)
% wherever the file is cut off, all complete records should be returned
ws      = warning('off','readIDF:truncated');
cleanup = onCleanup(@() warning(ws));
for name={'v9_bino_trig','v9_remote','v7_bino_aux_trig'}
    file = fullfile(testCase.TestData.dir,[name{1} '.idf']);
    data = readBytes(file);
    full = readIDF(file);
    full = full.samples.timestamp;
    last = 0;
    ok   = true;
    for n=length(data)-900:7:length(data)-1
        rec  = readIDF(writeBytes(testCase,data(1:n)));
        t    = rec.samples.timestamp;
        ok   = ok && isequal(t,full(1:length(t))) && length(t)>=last;
        last = length(t);
    end
    verifyTrue(testCase,ok,name{1});
    verifyEqual(testCase,last,length(full),name{1});
end
clear cleanup
verifyWarning(testCase,@() readIDF(writeBytes(testCase,data(1:end-1))),'readIDF:truncated');
end

function testUnknownRecord(testCase)
data = readBytes(fullfile(testCase.TestData.dir,'v9_left_aux.idf'));
iEnd = strfind(char(data),['E' char(9) 'subject 1']);
file = writeBytes(testCase,[data(1:iEnd-1) 0 data(iEnd:end)]);
rec  = verifyWarning(testCase,@() readIDF(file),'readIDF:unknownRecord');
verifySize(testCase,rec.samples.timestamp,[45 1]);
end

function testNotIDF(testCase)
verifyError(testCase,@() readIDF('doesNotExist.idf'),'readIDF:cannotOpen');
verifyError(testCase,@() readIDF(writeBytes(testCase,[])),'readIDF:corruptHeader');
verifyError(testCase,@() readIDF(writeBytes(testCase,[4 zeros(1,100)])),'readIDF:unsupportedVersion');
verifyError(testCase,@() readIDF(writeBytes(testCase,[1 zeros(1,14) 1 zeros(1,100)])),'readIDF:unsupportedVersion');
verifyError(testCase,@() readIDF(writeBytes(testCase,[9 0 0 0])),'readIDF:corruptHeader');
end

function testETGFile(testCase)
% not supported, should refer to the Python version
verifyError(testCase,@() readIDF(writeBytes(testCase,[1 zeros(1,15) 'yaO+srrw'])),'readIDF:etgFile');
end

function data = readBytes(file)
fid  = fopen(file,'rb');
data = fread(fid,[1 inf],'*uint8');
fclose(fid);
end

function file = writeBytes(testCase,data)
file = testCase.TestData.tmp;
fid  = fopen(file,'wb');
fwrite(fid,data,'uint8');
fclose(fid);
end
