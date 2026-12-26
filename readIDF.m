function recording = readIDF(filename)
% READIDF  Read an SMI iView X data file (.idf), format versions 7, 8 and 9
%
%   recording = readIDF(filename)
%
% recording is a struct with fields:
%   idfVersion, datetime, scrPix [w h], subject, description, computerName,
%   osVersion, iViewVersion, fs (Hz), sampleInterval (microseconds),
%   geom.headDist (mm), geom.scrSz [w h] (mm), stimulusPath, columns
%   mirrored        [horizontal vertical]
%   units           struct with the unit of each kind of data in the file
%   diameterFactor  scale factor for pupil diameter given in the file. It is
%                   NOT applied: pupil diameters are returned as stored
%   calibration     method, quality and, depending on version, points (v7,v8)
%                   or position, raw data, deviation per calibration point
%                   and coefficients (v9)
%   acquisition     filter settings and trial separation info (v9)
%   msgs            timeStamp (uint64, microseconds), msg (cellstr), setNum
%   samples         one row per sample:
%     timestamp (uint64, microseconds), setNum (trial number), quality,
%     latency, validity [L R] (v9), pupConf (v9)
%     L and/or R, structs with data per eye:
%        rawPup [x y], pupDiam [x y], rawCR1, rawCR2, ... [x y], gaze [x y],
%        plane, mappedDiam (v9), eyePos [x y z], gazeVec [x y z]
%     headPos [x y z], headOri [a b c], aux (cellstr), trigger
% Fields for data that are not in the file are absent (strings: empty).
%
% Files from SMI's Eye Tracking Glasses are not supported, use the Python version
% (idf_exporter) for these.
%
% The file format is described in readme.md

fid = fopen(filename,'rb');
if fid==-1
    error('readIDF:cannotOpen','Could not open file "%s"',filename);
end
data = fread(fid,inf,'*uint8');
fclose(fid);

% encrypted files from SMI's Eye Tracking Glasses start with 1, then 15 zeros
if length(data)>=16 && data(1)==1 && all(data(2:16)==0)
    error('readIDF:etgFile','"%s" is an encrypted file from SMI''s Eye Tracking Glasses, which readIDF does not support. Use the Python version instead: idf_exporter. See readme.md for how',filename);
end

[recording,pos]        = readHeader(data);
[recording.msgs,recording.samples,recording.subject,recording.description] = ...
    readRecords(data,pos,recording.idfVersion,recording.columns);
end


% -------------------------------------------------------------------------
function [rec,pos] = readHeader(data)
% pos is the position (1-based) of the first record after the header
pos     = 1;
version = get(1,'int32');
if ~ismember(version,7:9)
    error('readIDF:unsupportedVersion','Not an IDF file, or IDF version not supported (version %d, supported are 7, 8 and 9)',version);
end

rec.idfVersion      = version;
rec.datetime        = datestr(get(1,'int32')/86400 + datenum(1970,1,1)); %#ok<DATST,DATNM>
rec.scrPix          = get(2,'int32');
[rec.subject,rec.description]                       = deal('');     % at end of file, filled in later
[rec.computerName,rec.osVersion,rec.iViewVersion]   = deal('');

cal.method = getString();
if version<9
    cal.points = getString();
else
    % method is a letter followed by the number of calibration points
    nPoint = str2double(cal.method(2:end));
    if isnan(nPoint)
        error('readIDF:calibrationMethod','Cannot get number of calibration points from calibration method "%s"',cal.method);
    end
    points          = reshape(get(nPoint*10,'double'),10,[]).';
    cal.position    = points(:, 1: 2);
    cal.rawL        = points(:, 3: 4);
    cal.rawR        = points(:, 5: 6);
    cal.deviationL  = points(:, 7: 8);
    cal.deviationR  = points(:, 9:10);
    cal.coeffL      = reshape(get(get(1,'int32')*2,'double'),2,[]).';
    cal.coeffR      = reshape(get(get(1,'int32')*2,'double'),2,[]).';
end
cal.quality         = get(1,'double');
rec.mirrored        = get(2,'int32')~=0;
rec.sampleInterval  = get(1,'int32');
rec.fs              = round(1000*1000/rec.sampleInterval);
rec.geom.headDist   = get(1,'int32');
rec.geom.scrSz      = get(2,'int32');
rec.stimulusPath    = getString();
rec.calibration     = cal;

if version>=9
    rec.computerName= getString();
    rec.osVersion   = getString();
    rec.iViewVersion= getString();
    val = get(10,'int32');
    rec.acquisition.heuristicFilter         = val(1)~=0;
    rec.acquisition.heuristicStage          = val(2);
    rec.acquisition.bilateralFilter         = val(3)~=0;
    rec.acquisition.gazeCursorFilter        = val(4)~=0;
    rec.acquisition.gazeCursorSaccadeLength = val(5);
    rec.acquisition.gazeCursorFilterDepth   = val(6);
    separators = {'unknown','trial','message'};
    if any(val(7)==0:2)
        rec.acquisition.separatorType       = separators{val(7)+1};
    else
        rec.acquisition.separatorType       = 'unknown';
    end
    rec.acquisition.trialCount              = val(8);
    rec.acquisition.needsPlaneFile          = val(9)~=0;
    % val(10) is the position of the 'E' record, not needed
end

rec.columns = regexp(getString(),'\S+','match');

names       = {'eyeX','eyeY','diameterX','diameterY','gazeX','gazeY','headPosition','headOrientation'};
unitNames   = {'px','mm','px^2','mm^2','deg'};
val         = get(8,'int32');
for u=1:8
    if any(val(u)==0:4)
        rec.units.(names{u}) = unitNames{val(u)+1};
    else
        rec.units.(names{u}) = sprintf('unknown (%d)',val(u));
    end
end
rec.diameterFactor = get(1,'double');

    function val = get(n,type)
        val = double(typecast(take(n*(4+4*strcmp(type,'double'))),type)).';
    end
    function str = getString()
        % length byte then text; if length byte is 255, uint16 with length follows
        n = double(take(1));
        if n==255
            n = double(typecast(take(2),'uint16'));
        end
        str = toText(take(n));
    end
    function bytes = take(n)
        if n<0 || pos+n-1>length(data)
            error('readIDF:corruptHeader','File ends before end of header');
        end
        bytes = data(pos:pos+n-1);
        pos   = pos+n;
    end
end


% -------------------------------------------------------------------------
function [msgs,samp,subject,description] = readRecords(data,pos,version,columns)
% What is in a sample depends on which columns are present, not on their order
first   = cellfun(@(x) x(1),columns);
eyes    = {'L','R'};
eyes    = eyes([any(first=='L') any(first=='R')]);
hasHead = any(first=='H');
hasBall = hasHead || any(~cellfun(@isempty,regexp(columns,'^[LR]Eyeball','once')));
hasAux  = any(first=='A');
hasTrig = any(strncmp(columns,'Trig',4));
iCR     = regexp(columns,'^[LR]Cr(\d+)','tokens','once');
iCR     = str2double([iCR{:}]);
nCR     = max([iCR -1])+1;      % columns count from zero. Same number for both eyes

% list fields in order of storage: eye, name, number of elements, type
fields  = {'','setNum',1,'uint32'; '','quality',1,'uint32'; '','latency',1,'uint32'};
if version>=9
    fields = [fields; {'','validity',2,'uint8'; '','pupConf',1,'uint8'}];
end
for e=1:length(eyes)
    fields = [fields; {eyes{e},'rawPup',2,'double'; eyes{e},'pupDiam',2,'double'}]; %#ok<AGROW>
    for c=1:nCR
        fields = [fields; {eyes{e},sprintf('rawCR%d',c),2,'double'}]; %#ok<AGROW>
    end
end
for e=1:length(eyes)
    fields = [fields; {eyes{e},'gaze',2,'double'; eyes{e},'plane',1,'int32'}]; %#ok<AGROW>
    if version>=9
        fields = [fields; {eyes{e},'mappedDiam',1,'double'}]; %#ok<AGROW>
    end
end
if hasHead
    fields = [fields; {'','headPos',3,'double'; '','headOri',3,'double'}];
end
if hasBall
    for e=1:length(eyes)
        fields = [fields; {eyes{e},'eyePos',3,'double'; eyes{e},'gazeVec',3,'double'}]; %#ok<AGROW>
    end
end
sizes   = struct('uint8',1,'int32',4,'uint32',4,'double',8);
nBytes  = cellfun(@(n,t) n*sizes.(t),fields(:,3),fields(:,4));
offsets = 9+[0; cumsum(nBytes)];    % record starts with type (1 byte) and timestamp (8 bytes)
nFixed  = offsets(end);             % size of sample, without aux and trigger
nTrig   = 4*hasTrig;
nAux    = hasAux*(1+(version>=9));  % number of aux strings per sample

% find where each of the records is
nData   = length(data);
sStart  = zeros(1024,1);    nSamp = 0;  % start of each sample
sTrig   = zeros(1024,1);                % start of trigger in each sample
aux     = zeros(4,0);                   % sample, column, start and length of text of non-empty aux strings
mStart  = zeros(1,0);                   % start of each message
mText   = zeros(2,0);                   % start and length of text of each message
mSamp   = zeros(1,0);                   % number of samples before each message
[subject,description] = deal('');
truncated = false;
while pos<=nData
    switch data(pos)
        case 83     % 'S'
            if ~hasAux
                % samples have fixed size, so find a whole run of them at once
                nByte   = nFixed+nTrig;
                nMax    = floor((nData-pos+1)/nByte);
                n       = 0;
                block   = 64;
                while n<nMax
                    qSamp = data(pos+(n:min(n+block,nMax)-1)*nByte)==83;
                    iEnd  = find(~qSamp,1);
                    if ~isempty(iEnd)
                        n = n+iEnd-1;
                        break;
                    end
                    n     = n+length(qSamp);
                    block = block*2;
                end
                if n==0
                    truncated = true;
                    break;
                end
                starts  = pos+(0:n-1).'*nByte;
                trigs   = starts+nFixed;
                next    = pos+n*nByte;
            else
                starts  = pos;
                next    = pos+nFixed;
                n       = 1;
                for a=1:nAux
                    [iText,nText] = stringAt(data,next);
                    if isnan(nText)
                        truncated = true;
                        break;
                    end
                    if nText
                        aux(:,end+1) = [nSamp+1; a; iText; nText]; %#ok<AGROW>
                    end
                    next = iText+nText;
                end
                trigs   = next;
                next    = next+nTrig;
                truncated = truncated || next-1>nData;
                if truncated
                    aux(:,aux(1,:)>nSamp) = [];
                    break;
                end
            end
            if nSamp+n>length(sStart)
                sStart(2*(nSamp+n)) = 0;
                sTrig (2*(nSamp+n)) = 0;
            end
            sStart(nSamp+(1:n)) = starts;
            sTrig (nSamp+(1:n)) = trigs;
            nSamp = nSamp+n;
            pos   = next;
        case 77     % 'M'
            [iText,nText]   = stringAt(data,pos+9);
            next            = iText+nText+4*(version>=8);
            truncated       = isnan(nText) || next-1>nData;
            if truncated
                break;
            end
            mStart(end+1)   = pos;              %#ok<AGROW>
            mText(:,end+1)  = [iText; nText];   %#ok<AGROW>
            mSamp(end+1)    = nSamp;            %#ok<AGROW>
            pos             = next;
        case 69     % 'E', end of data
            [iText,nText]   = stringAt(data,pos+1);
            truncated       = isnan(nText);
            if truncated
                break;
            end
            subject         = toText(data(iText:iText+nText-1));
            [iText,nText]   = stringAt(data,iText+nText);
            truncated       = isnan(nText);
            if truncated
                break;
            end
            description     = toText(data(iText:iText+nText-1));
            break;
        otherwise
            warning('readIDF:unknownRecord','Unknown record type (%d) at byte %d of %d. Returning the data before it',data(pos),pos-1,nData);
            break;
    end
end
if truncated
    warning('readIDF:truncated','File ends in the middle of a record (at byte %d of %d). Returning the data before it',pos-1,nData);
end

% now get data out of the records
msgs.timeStamp  = getTime(data,mStart(:)+1);
msgs.msg        = arrayfun(@(i,n) toText(data(i:i+n-1)),mText(1,:).',mText(2,:).','UniformOutput',false);
sStart          = sStart(1:nSamp);
samp.timestamp  = getTime(data,sStart+1);
for f=1:size(fields,1)
    val = double(extract(data,sStart+offsets(f),fields{f,3},fields{f,4}));
    if isempty(fields{f,1})
        samp.(fields{f,2}) = val;
    else
        samp.(fields{f,1}).(fields{f,2}) = val;
    end
end
if version>=8
    msgs.setNum = double(extract(data,sum(mText,1).',1,'uint32'));
elseif nSamp
    % not stored in the file, use that of the sample before the message
    msgs.setNum = samp.setNum(max(mSamp(:),1));
else
    msgs.setNum = nan(length(mStart),1);
end
if hasAux
    samp.aux    = repmat({''},nSamp,nAux);
    for a=1:size(aux,2)
        samp.aux{aux(1,a),aux(2,a)} = toText(data(aux(3,a)+(0:aux(4,a)-1)));
    end
end
if hasTrig
    samp.trigger = double(extract(data,sTrig(1:nSamp),1,'uint32'));
end
end


function [iText,nText] = stringAt(data,pos)
% get start and length of the text of a string stored at pos. nText is nan if
% the string is not completely in the file
iText = pos+1;
nText = nan;
if pos>length(data)
    return
end
n = double(data(pos));
if n==255       % length does not fit in a byte, uint16 with length follows
    if pos+2>length(data)
        return
    end
    n     = double(data(pos+1))+256*double(data(pos+2));
    iText = pos+3;
end
if iText+n-1<=length(data)
    nText = n;
end
end


function str = toText(bytes)
if isempty(bytes)
    str = '';       % and not 1x0
else
    str = char(bytes(:).');
end
end


function time = getTime(data,start)
% stored as two uint32s, most significant one first
time = extract(data,start,2,'uint32');
time = bitshift(uint64(time(:,1)),32)+uint64(time(:,2));
end


function val = extract(data,start,nElem,type)
% get nElem consecutive values of given type at each of the start positions
sizes = struct('uint8',1,'int32',4,'uint32',4,'double',8);
idx   = bsxfun(@plus,start(:).',(0:nElem*sizes.(type)-1).');
val   = reshape(typecast(reshape(data(idx),[],1),type),nElem,[]).';
end
